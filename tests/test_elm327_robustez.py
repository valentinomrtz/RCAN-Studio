"""ELM327 ante fallos del enlace y del chip: saturación, reinicios, cancelación, cierre y seguridad."""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_elm327 import FakePort, drain
from test_obd_live import FakeCar, collect, pids

from reversecan.core import elm327, obd_live
from reversecan.core.elm327 import Elm327Bus, Elm327Error
from reversecan.core.obd_live import ObdPoller
from reversecan.core.sources import FrameSource, SourceConfig, SourceKind, create_source

READ_PIDS = re.compile(r"0201[0-9A-F]{2}\Z")  # única petición que puede salir al bus: modo 01, un PID


class StrictPort(FakePort):
    """Como el chip real: cualquier carácter interrumpe ``ATMA`` y el resto se toma como otro comando."""

    def __init__(self, *args, late=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.busy = False
        self.late = list(late)  # (retraso, bytes) que llegan tras cada ATMA
        self.timers: list[threading.Timer] = []

    def _arrive(self, data):
        self.out += data
        if b">" in data:
            self.busy = False

    def write(self, data):
        if self.busy:
            self.busy = False
            self.out += b"STOPPED\r\r>"
            data = data[1:]
            if not data:
                return
        if data == b"TMA\r":
            self.out += b"?\r\r>"
            return
        super().write(data)
        if data == b"ATMA\r":
            self.busy = b">" not in self.out
            if self.late:
                delay, text = self.late.pop(0)
                timer = threading.Timer(delay, self._arrive, (text,))
                timer.daemon = True
                timer.start()


def live_car(monkeypatch, mask=(1 << 27) | (1 << 20) | (1 << 19)):
    monkeypatch.setattr(obd_live, "RETRY_S", 0.05)
    car = FakeCar()
    car.REPLIES = {**FakeCar.REPLIES, 0x00: f"064100{mask:08X}"}
    return car


def use_port(monkeypatch, port):
    real = elm327.Elm327Bus
    monkeypatch.setattr(elm327, "Elm327Bus", lambda *a, **k: real(*a, port=port, **k))


def elm_source(read_only=True, **extra):
    return create_source(SourceConfig(kind=SourceKind.HARDWARE, interface="elm327", channel="X",
                                      read_only=read_only, extra=extra))


# ---------------------------------------------------------------------- escucha
def test_waits_for_prompt_after_buffer_full():
    """El «>» puede llegar después que BUFFER FULL: reanudar antes interrumpiría la propia escucha."""
    port = StrictPort(monitor=[b"1382AABB\rBUFFER FULL\r", b"1382EEFF\r"], late=[(0.1, b"\r>")])
    bus = Elm327Bus("X", port=port)
    assert [bytes(m.data) for m in drain(bus, 0.8)] == [b"\xaa\xbb", b"\xee\xff"]
    assert port.commands.count("ATMA") == 2


def test_resumes_if_prompt_after_buffer_full_is_lost():
    port = FakePort(monitor=[b"1382AABB\rBUFFER FULL\r", b"1382EEFF\r"])
    assert len(drain(Elm327Bus("X", port=port), 1.6)) == 2


def test_one_rejected_command_does_not_end_a_working_session():
    port = FakePort(monitor=[b"1382AABB\rBUFFER FULL\r\r>", b"?\r\r>", b"1382EEFF\r"])
    assert len(drain(Elm327Bus("X", port=port), 0.6)) == 2


def test_repeated_rejection_is_reported():
    port = FakePort(monitor=[b"1382AABB\rBUFFER FULL\r\r>", *[b"?\r\r>"] * 3])
    with pytest.raises(Elm327Error):
        drain(Elm327Bus("X", port=port), 1.0)


def test_frames_split_in_any_place():
    text = b"1382AABB\r13980102030405060708\r1380\r"
    port = FakePort(monitor=[b""])
    bus = Elm327Bus("X", port=port)
    bus.start_monitor()
    for i in range(len(text)):
        bus._feed(text[i : i + 1])
    assert [(m.arbitration_id, len(m.data)) for m in drain(bus, 0.05)] == [(0x138, 2), (0x139, 8), (0x138, 0)]
    assert bus.bad_lines == 0


def test_warns_when_chip_cannot_listen_silently(monkeypatch):
    port = FakePort(unsupported={"ATCSM1"})
    use_port(monkeypatch, port)
    source = elm_source(ids="138")
    source.start()
    try:
        kind, text = source.events.get(timeout=2)
        assert kind == "info" and "ACK" in text
    finally:
        source.stop()


def test_broken_link_is_reported_and_port_closed(monkeypatch):
    from serial import SerialException

    class Unplugged(FakePort):
        def read(self, n):
            if "ATMA" in self.commands and not self.out:
                raise SerialException("dispositivo desconectado")
            return super().read(n)

    port = Unplugged(monitor=[b"1382AABB\r"])
    use_port(monkeypatch, port)
    source = elm_source(ids="")
    source.start()
    assert source.events.get(timeout=2)[0] == "error"
    assert source.frames.get(timeout=1).arbitration_id == 0x138
    source.stop()
    assert port.closed


# ---------------------------------------------------------------------- cierre y cancelación
class Mute(FakeCar):
    """Deja de contestar a todo cuando ``mute`` es cierto (adaptador colgado o fuera de alcance)."""

    mute = False

    def write(self, data):
        if self.mute:
            self.commands.append(data.decode().strip())
        else:
            super().write(data)


def test_stop_is_quick_while_adapter_does_not_answer(monkeypatch):
    port = Mute()
    port.REPLIES = {**FakeCar.REPLIES, 0x00: "0641000818000" + "0"}
    use_port(monkeypatch, port)
    source = elm_source(read_only=False, ids="", obd_live=True)
    source.start()
    source.frames.get(timeout=3)
    port.mute = True
    deadline = time.monotonic() + 5
    while "ATZ" not in port.commands[-3:] and time.monotonic() < deadline:
        time.sleep(0.02)
    start = time.monotonic()
    source.stop()
    assert time.monotonic() - start < 1.0
    assert port.closed


def test_connection_can_be_cancelled(monkeypatch):
    port = Mute()
    port.mute = True
    use_port(monkeypatch, port)
    source = elm_source(ids="")
    errors = []

    def connect():
        try:
            source.start()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=connect)
    thread.start()
    time.sleep(0.7)  # ya espera la respuesta a ATZ, que tardaría 5 s en vencer
    source.cancel()
    thread.join(1.0)
    assert not thread.is_alive() and isinstance(errors[0], Elm327Error)
    assert port.closed


def test_resource_is_released_if_thread_ends_after_the_timeout():
    release, closed = threading.Event(), threading.Event()

    class Slow(FrameSource):
        stop_timeout = 0.05

        def _run(self):
            release.wait(5)

        def close(self):
            closed.set()

    source = Slow(SourceConfig())
    source.start()
    with pytest.raises(TimeoutError):
        source.stop()
    assert not closed.is_set()  # el hilo aún usa el recurso
    release.set()
    assert closed.wait(2)


# ---------------------------------------------------------------------- OBD-II en directo
def test_retries_a_lost_supported_pids_reply(monkeypatch):
    car = live_car(monkeypatch, mask=(1 << 20) | 1)  # 0x0C y el bloque 0x21-0x40
    car.REPLIES |= {0x20: f"064120{1 << 17:08X}", 0x2F: "03412F80"}
    real, lost = car.write, []

    def write(data):
        if data == b"020120\r" and not lost:
            lost.append(data)
            car.commands.append("020120")
            car.out += b"NO DATA\r\r>"
        else:
            real(data)

    car.write = write
    poller = ObdPoller(Elm327Bus("X", port=car))
    collect(poller, lambda out: 0x2F in pids(out), limit=3)


def test_truncated_supported_pids_reply_is_ignored(monkeypatch):
    """Sin DLC visible (clon sin ATD1) una respuesta a la que le faltan bytes daría PID equivocados."""
    car = live_car(monkeypatch)
    car.unsupported = {"ATD1"}
    car.awake = False
    poller = ObdPoller(Elm327Bus("X", port=car))
    real = car.write
    car.write = lambda data: (setattr(car, "out", car.out + b"7E80641008002\r\r>")
                              if data == b"020100\r" else real(data))
    for _ in range(10):
        poller.recv(0.05)
    assert not poller._fast and not poller._slow


def test_mute_adapter_is_notified_once(monkeypatch):
    monkeypatch.setattr(obd_live, "RETRY_S", 0.01)

    class DeadBus:
        def obd_query(self, *_a, **_k):
            raise Elm327Error("mudo")

        def reset(self):
            raise Elm327Error("mudo")

    poller = ObdPoller(DeadBus())
    for _ in range(12):
        poller.recv(0.05)
    assert len([n for n in poller.notices if "adaptador" in n]) == 1


@pytest.mark.parametrize("silent", [False, True])
def test_reset_between_queries_does_not_change_what_is_sent(monkeypatch, silent):
    """Tras reiniciarse, el chip vuelve al formato OBD y «02 01 0C» pasaría a ser una petición del modo 02."""

    class Resettable(FakeCar):
        default_config = False
        bad_requests = 0

        def write(self, data):
            text = data.decode().strip()
            if text == "ATCAF0":
                self.default_config = False
            if self.default_config and text and not text.startswith("AT"):
                self.bad_requests += 1
                self.commands.append(text)
                self.out += data + b"NO DATA\r\r>"  # con eco, como tras un reinicio
                return
            super().write(data)

    monkeypatch.setattr(obd_live, "RETRY_S", 0.05)
    car = Resettable()
    car.REPLIES = {**FakeCar.REPLIES, 0x00: f"064100{(1 << 27) | (1 << 20) | (1 << 19):08X}"}
    poller = ObdPoller(Elm327Bus("X", port=car))
    collect(poller, lambda out: 0x0C in pids(out))
    car.default_config = True
    car.out += b"" if silent else b"\r\rLV RESET\r\r>"
    car.commands.clear()
    collect(poller, lambda out: "ATCAF0" in car.commands and 0x0C in pids(out[-3:]))
    # Si el aviso de reinicio está en el búfer no sale nada; si se perdió, el eco lo delata a la primera.
    assert car.bad_requests == (1 if silent else 0)


def test_adapter_that_always_echoes_still_works(monkeypatch):
    car = live_car(monkeypatch)
    real = car.write

    def write(data):
        if data != b" ":
            car.out += data
        real(data)

    car.write = write
    poller = ObdPoller(Elm327Bus("X", port=car))
    collect(poller, lambda out: pids(out).count(0x0C) >= 4, limit=4)
    assert car.commands.count("ATZ") == 1


# ---------------------------------------------------------------------- invariantes de seguridad
def test_listening_never_puts_anything_on_the_bus(monkeypatch):
    port = FakePort(monitor=[b"1382AABB\rBUFFER FULL\r\r>", b"CAN ERROR\r\r>", b"NO DATA\r\r>", b"1382AABB\r"])
    use_port(monkeypatch, port)
    source = elm_source(read_only=False, ids="138")
    source.start()
    try:
        source.frames.get(timeout=2)
        source.frames.get(timeout=3)
        with pytest.raises(PermissionError):
            source.send(source.frames)
    finally:
        source.stop()
    assert port.commands.count("ATMA") >= 4
    assert all(c.startswith("AT") for c in port.commands)
    # Comandos AT que harían transmitir al chip: respuesta/mensajes de activación, RTR y monitorización con ACK.
    assert not any(c.startswith(("ATRTR", "ATSW", "ATWM", "ATFI", "ATSI", "ATCSM0", "ATPP")) for c in port.commands)
    assert "ATCSM1" in port.commands


def test_live_only_sends_mode_01_reads(monkeypatch):
    car = live_car(monkeypatch)
    use_port(monkeypatch, car)
    source = elm_source(read_only=False, ids="", obd_live=True)
    assert not source.can_transmit
    source.start()
    try:
        for _ in range(20):
            source.frames.get(timeout=2)
    finally:
        source.stop()
    requests = [c for c in car.commands if not c.startswith("AT")]
    assert requests and all(READ_PIDS.match(c) for c in requests)


@pytest.mark.parametrize("payload", [b"\x02\x0c", b"\x03\x00", b"\x04\x00", b"\x08\x01", b"\x09\x02", b"\x2e\x01",
                                     b"\x01", b"\x01\x0c\x0d", b""])
def test_any_other_request_is_refused(payload):
    port = FakePort()
    bus = Elm327Bus("X", port=port)
    before = list(port.commands)
    with pytest.raises(ValueError):
        bus.obd_query(payload)
    assert port.commands == before


def test_live_needs_an_explicit_non_read_only_connection(monkeypatch):
    port = FakePort()
    use_port(monkeypatch, port)
    with pytest.raises(PermissionError):
        elm_source(read_only=True, ids="", obd_live=True).start()
    assert not port.commands


def test_python_can_is_loaded_before_the_first_frame():
    """Importar python-can tarda segundos: hacerlo al llegar la primera trama dejaba el puerto sin leer."""
    code = (
        "import sys; sys.path[:0] = ['src', 'tests']\n"
        "from test_elm327 import FakePort\n"
        "from reversecan.core.elm327 import Elm327Bus\n"
        "sys.modules.pop('can', None)\n"
        "Elm327Bus('X', port=FakePort())\n"
        "raise SystemExit(0 if 'can' in sys.modules else 1)\n"
    )
    root = Path(__file__).resolve().parents[1]
    assert subprocess.run([sys.executable, "-B", "-c", code], cwd=root, timeout=120, check=False).returncode == 0
