"""OBD-II en directo: DBC multiplexado, sondeo, coche dormido y reinicio del adaptador."""

from __future__ import annotations

import time
from typing import ClassVar

import pytest
from test_elm327 import FakePort

from reversecan.core import obd_live
from reversecan.core.diag import OBD_PIDS
from reversecan.core.elm327 import Elm327Bus
from reversecan.core.obd_live import ObdPoller, obd_database, signal_name

KEY = (0x7E8, False)


class FakeCar(FakePort):
    """Respuestas tomadas del BMW F20 real (7E8), con contacto y reinicio simulables."""

    REPLIES: ClassVar = {0x0C: "04410C0C2A", 0x0D: "03410D00", 0x05: "0341057E"}

    def __init__(self):
        super().__init__(banner=b"ELM327 v1.4")
        self.awake = True
        self.reset_once = False

    def write(self, data):
        text = data.decode().strip()
        if text and not text.startswith("AT"):
            self.commands.append(text)
            if self.reset_once:
                self.reset_once = False
                self.out += b"LV RESET\r\r>"
                return
            assert text.startswith("0201")
            reply = self.REPLIES.get(int(text[4:], 16)) if self.awake else None
            if not reply:
                self.out += b"NO DATA\r\r>"
            else:
                self.out += f"7E88{reply.ljust(16, 'A')}\r\r>".encode()
            return
        super().write(data)


@pytest.fixture
def car(monkeypatch):
    monkeypatch.setattr(obd_live, "RETRY_S", 0.05)
    port = FakeCar()
    # 0x05, 0x0C y 0x0D admitidos
    port.REPLIES = {**FakeCar.REPLIES, 0x00: f"064100{(1 << 27) | (1 << 20) | (1 << 19):08X}"}
    return port


def collect(poller, until, limit=10.0):
    out, end = [], time.monotonic() + limit
    while time.monotonic() < end:
        msg = poller.recv(0.05)
        if msg is not None:
            out.append(msg)
        if until(out):
            return out
    raise AssertionError(f"no se cumplió la condición; {len(out)} tramas")


def pids(msgs):
    return [m.data[2] for m in msgs if m.arbitration_id == 0x7E8]


def test_database_matches_every_formula():
    db = obd_database()
    assert db.is_multiplexed(KEY) and not db.modified
    assert len({signal_name(p) for p in OBD_PIDS}) == len(OBD_PIDS)
    for pid, (_n, unit, size, formula) in OBD_PIDS.items():
        raw = bytes([0x5A, 0x3C, 0x81, 0x07][:size])
        frame = (bytes([size + 2, 0x41, pid]) + raw).ljust(8, b"\xaa")
        decoded = {d.name: d for d in db.decode(KEY, frame)}
        assert set(decoded) == {"PID", signal_name(pid)}
        assert decoded[signal_name(pid)].raw_numeric == pytest.approx(formula(raw))
        assert decoded[signal_name(pid)].unit == unit


def test_polls_only_supported_pids_and_fast_ones_more_often(car):
    poller = ObdPoller(Elm327Bus("X", port=car))
    seen = pids(collect(poller, lambda out: len(out) >= 40))
    assert set(seen) == {0x00, 0x05, 0x0C, 0x0D}
    assert "3 lecturas" in poller.notices[0]


def test_waits_for_ignition(car):
    car.awake = False
    poller = ObdPoller(Elm327Bus("X", port=car))
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        poller.recv(0.05)
    assert "contacto" in poller.notices[0]
    car.awake = True
    collect(poller, lambda out: 0x0C in pids(out))


def test_recovers_from_reset_while_cranking(car):
    poller = ObdPoller(Elm327Bus("X", port=car))
    collect(poller, lambda out: 0x0C in pids(out))
    car.reset_once = True
    car.commands.clear()
    collect(poller, lambda out: "ATH1" in car.commands and 0x0C in pids(out[-3:]))


def test_window_plots_multiplexed_values(qtbot, car):
    from reversecan.core.frame import CanFrame
    from reversecan.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window._show_obd_live()
    frames = [CanFrame(i * 0.1, 0x7E8, bytes.fromhex(h)) for i, h in enumerate(
        ("04410C0C2AAAAAAA", "03410D00AAAAAAAA", "0341057EAAAAAAAA", "04410C1900AAAAAA"))]
    window.store.ingest(frames)
    window.plot.feed(frames)
    rpm = window.plot.series[("sig", KEY, "RPM_del_motor")]
    assert list(rpm.ys) == [778.5, 1600.0]
    window.inspector.set_key(KEY)
    window.inspector.refresh()
    table = window.inspector.signals
    shown = {name: table.item(r, 2).text() for r, name in enumerate(window.inspector._signal_rows)}
    assert shown["RPM_del_motor"] == "1600" and shown["Temperatura_del_refrigerante"] == "86"


def test_dialog_live_mode_is_never_remembered(qtbot):
    from reversecan.core.sources import SourceKind
    from reversecan.ui.dialogs import ConnectDialog

    dlg = ConnectDialog(None, SourceKind.HARDWARE)
    qtbot.addWidget(dlg)
    dlg.iface.setCurrentIndex(dlg.iface.findData("elm327"))
    assert not dlg.elm_live.isChecked()
    dlg.elm_live.setChecked(True)
    cfg = dlg.config()
    assert cfg.extra["obd_live"] and not cfg.read_only
    dlg.elm_live.setChecked(False)
    assert "obd_live" not in dlg.config().extra and dlg.config().read_only
