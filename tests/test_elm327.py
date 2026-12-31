"""ELM327: parser, filtros y driver frente a un chip simulado (respuestas según la hoja de datos)."""

from __future__ import annotations

import time

import pytest

from reversecan.core import elm327
from reversecan.core.elm327 import Elm327Bus, Elm327Error, filter_and_mask, parse_ids, parse_line
from reversecan.core.sources import SourceConfig, SourceKind, create_source


class FakePort:
    """ELM327 mínimo: contesta a los AT y, con ATMA, vuelca los guiones preparados uno por arranque."""

    def __init__(self, monitor=(), unsupported=(), obd=b"", banner=b"ELM327 v1.5"):
        self.monitor = list(monitor)
        self.unsupported = set(unsupported)
        self.obd = obd
        self.banner = banner
        self.commands: list[str] = []
        self.out = b""
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.out)

    def read(self, n):
        if not self.out:
            time.sleep(0.005)
        data, self.out = self.out[:n], self.out[n:]
        return data

    def reset_input_buffer(self):
        self.out = b""

    def write(self, data):
        if data == b" ":
            self.out += b"STOPPED\r\r>"
            return
        cmd = data.decode().strip()
        self.commands.append(cmd)
        if cmd == "ATMA":
            self.out += self.monitor.pop(0) if self.monitor else b""
        elif cmd in self.unsupported:
            self.out += b"?\r\r>"
        elif cmd in ("ATZ", "ATI"):
            self.out += b"\r\r" + self.banner + b"\r\r>"
        elif cmd.startswith("AT"):
            self.out += b"OK\r\r>"
        else:
            self.out += self.obd + b"\r\r>"

    def close(self):
        self.closed = True


def drain(bus, timeout=0.5):
    out = []
    while (msg := bus.recv(timeout)) is not None:
        out.append(msg)
    return out


@pytest.mark.parametrize(
    ("line", "with_dlc", "expected"),
    [
        ("138801020304050607FF", True, (0x138, False, bytes.fromhex("01020304050607FF"))),
        ("138 2 AA BB", True, (0x138, False, b"\xaa\xbb")),
        ("1380", True, (0x138, False, b"")),
        ("18DAF1102AABB", True, (0x18DAF110, True, b"\xaa\xbb")),
        ("138AABB", False, (0x138, False, b"\xaa\xbb")),
        ("18DAF110AABB", False, (0x18DAF110, True, b"\xaa\xbb")),
        ("1388010203040506", True, None),  # se perdieron bytes por el camino
        ("NO DATA", True, None),
        ("", True, None),
        ("1", False, None),
        ("FFF2AABB", True, None),  # 0xFFF no cabe en 11 bits
    ],
)
def test_parse_line(line, with_dlc, expected):
    assert parse_line(line, with_dlc) == expected


def test_filter_covers_all_ids():
    ids = parse_ids("138, 139 13A")
    value, mask = filter_and_mask(ids, extended=False)
    assert (value, mask) == (0x138, 0x7FC)
    assert all(i & mask == value for i in ids)
    assert filter_and_mask([0x7E8], False) == (0x7E8, 0x7FF)
    with pytest.raises(ValueError):
        parse_ids("13G")


def test_setup_is_passive_and_configures_filter():
    port = FakePort()
    Elm327Bus("X", ids="138,139", port=port)
    assert {"ATCSM1", "ATCAF0", "ATH1", "ATTP6", "ATCF138", "ATCM7FE"} <= set(port.commands)
    assert all(c.startswith("AT") for c in port.commands)  # ninguna petición sale al bus


def test_custom_protocol_for_125k_and_rejects_1m():
    port = FakePort()
    Elm327Bus("X", bitrate=125_000, port=port)
    assert "ATPBE004" in port.commands and "ATTPB" in port.commands
    with pytest.raises(ValueError):
        Elm327Bus("X", bitrate=1_000_000, port=FakePort())


def test_resumes_after_buffer_full_and_drops_cut_line():
    port = FakePort(monitor=[b"1382AABB\r1392CCDD\r13A8010BUFFER FULL\r\r>", b"1382EEFF\r"])
    bus = Elm327Bus("X", port=port)
    msgs = drain(bus)
    assert [(m.arbitration_id, bytes(m.data)) for m in msgs] == [
        (0x138, b"\xaa\xbb"), (0x139, b"\xcc\xdd"), (0x138, b"\xee\xff"),
    ]
    assert bus.overflows == 1 and port.commands.count("ATMA") == 2
    stamps = [m.timestamp for m in msgs]
    assert stamps == sorted(set(stamps))


def test_software_filter_removes_ids_the_mask_lets_through():
    bus = Elm327Bus("X", ids="138,13B", port=FakePort(monitor=[b"1381AA\r1391BB\r13B1CC\r"]))
    assert [m.arbitration_id for m in drain(bus)] == [0x138, 0x13B]


def test_errors_and_unsupported_dlc():
    port = FakePort(monitor=[b"138AABB\r138AABB<RX ERROR\r"], unsupported={"ATD1", "ATCSM1"})
    bus = Elm327Bus("X", port=port)
    msgs = drain(bus)
    assert [m.is_error_frame for m in msgs] == [False, True]
    assert not bus.listen_only_confirmed


@pytest.mark.parametrize("text", [b"?\r\r>", b"\rLV RESET\r\r>", b"ELM327 v1.5\r\r>"])
def test_fatal_messages_are_reported(text):
    bus = Elm327Bus("X", port=FakePort(monitor=[text]))
    with pytest.raises(Elm327Error):
        drain(bus)


def test_late_reply_from_previous_session_does_not_desync():
    class Laggy(FakePort):
        """Entrega cada respuesta 150 ms después, como un enlace Bluetooth lento."""

        def __init__(self):
            super().__init__(monitor=[b"1381AA\r"])
            self.ready = 0.0

        def write(self, data):
            super().write(data)
            self.ready = time.monotonic() + 0.15

        def reset_input_buffer(self):
            if time.monotonic() >= self.ready:
                super().reset_input_buffer()

        def read(self, n):
            if time.monotonic() < self.ready:
                time.sleep(0.01)
                return b""
            return super().read(n)

    bus = Elm327Bus("X", port=Laggy())
    assert bus.version == "ELM327 v1.5" and not bus.unsupported
    assert [m.arbitration_id for m in drain(bus)] == [0x138]


def test_not_an_elm327_closes_port():
    port = FakePort(banner=b"HOLA")
    with pytest.raises(Elm327Error):
        Elm327Bus("X", port=port)
    assert port.closed


def test_obd_query_returns_request_and_reply_but_only_reads():
    port = FakePort(obd=b"7E88 04 41 0C 1A F8 00 00 00".replace(b" ", b""))
    bus = Elm327Bus("X", port=port)
    sent, reply = bus.obd_query(b"\x01\x0c")
    assert port.commands[-1] == "02010C"
    assert (sent.arbitration_id, reply.arbitration_id) == (0x7DF, 0x7E8)
    with pytest.raises(ValueError):
        bus.obd_query(b"\x04\x00")  # borrar averías


def test_source_never_transmits_and_warns_when_saturated(monkeypatch):
    port = FakePort(monitor=[b"1382AABB\rBUFFER FULL\r\r>", b"1382AABB\r"])
    real = elm327.Elm327Bus
    monkeypatch.setattr(elm327, "Elm327Bus", lambda *a, **k: real(*a, port=port, **k))
    source = create_source(
        SourceConfig(kind=SourceKind.HARDWARE, interface="elm327", channel="X", read_only=False, extra={"ids": "138"})
    )
    assert not source.can_transmit
    source.start()
    try:
        assert source.frames.get(timeout=2).arbitration_id == 0x138
        kind, text = source.events.get(timeout=2)
        assert kind == "info" and "saturado" in text
    finally:
        source.stop()
    assert port.closed


def test_connect_dialog_elm327(qtbot):
    from PySide6.QtCore import QSettings

    from reversecan.ui.dialogs import ConnectDialog

    settings = QSettings()
    before = {k: settings.value(k) for k in settings.allKeys()}
    dlg = ConnectDialog(None, SourceKind.HARDWARE)
    qtbot.addWidget(dlg)
    dlg.iface.setCurrentIndex(dlg.iface.findData("elm327"))
    dlg.channel.setText("COM9")
    dlg.elm_ids.setText("138")
    cfg = dlg.config()
    assert cfg.read_only and not dlg.read_only.isEnabled() and not dlg.autobaud_btn.isEnabled()
    assert cfg.extra == {"ids": "138", "extended": dlg.elm_ext.isChecked()}
    dlg.iface.setCurrentIndex(dlg.iface.findData("pcan"))
    assert dlg.config().extra == {} and dlg.read_only.isEnabled()
    assert {k: settings.value(k) for k in settings.allKeys()} == before
