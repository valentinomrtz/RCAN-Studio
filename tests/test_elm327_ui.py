"""ELM327 en la interfaz: conexión sin bloquear la ventana y casilla de OBD en directo."""

from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QProgressDialog
from test_elm327 import FakePort
from test_elm327_robustez import Mute, use_port

from reversecan.core.sources import SourceConfig, SourceKind
from reversecan.ui.dialogs import ConnectDialog
from reversecan.ui.main_window import MainWindow


class FakeSettings(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    setValue = dict.__setitem__


@pytest.fixture
def window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    yield window
    window.disconnect_source()


@pytest.fixture
def dialog(qtbot):
    dlg = ConnectDialog(None, SourceKind.HARDWARE)
    qtbot.addWidget(dlg)
    dlg.settings = FakeSettings()
    return dlg


def choose(dlg, key):
    dlg.iface.setCurrentIndex(dlg.iface.findData(key))


ELM = SourceConfig(kind=SourceKind.HARDWARE, interface="elm327", channel="X", extra={"ids": "138"})


def test_window_stays_alive_while_connecting(window, monkeypatch):
    port = FakePort(monitor=[b"1382AABB\r"])
    use_port(monkeypatch, port)
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(20)
    window.start_source(ELM)
    timer.stop()
    assert window.source is not None and window.source.running
    assert len(ticks) > 5  # la configuración del chip dura cerca de 1 s


def test_connecting_can_be_cancelled(window, monkeypatch):
    port = Mute()
    port.mute = True
    use_port(monkeypatch, port)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: pytest.fail("cancelar no es un error"))
    QTimer.singleShot(500, lambda: window.findChild(QProgressDialog).canceled.emit())
    start = time.monotonic()
    window.start_source(ELM)
    assert time.monotonic() - start < 2.5 and window.source is None
    deadline = time.monotonic() + 2
    while not port.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert port.closed
    assert not [t for t in threading.enumerate() if t.name == "Conexión"]


def test_connection_error_is_shown(window, monkeypatch):
    port = FakePort(banner=b"HOLA")
    use_port(monkeypatch, port)
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: shown.append(a[2]))
    window.start_source(ELM)
    assert window.source is None and "ELM327" in shown[0] and port.closed


def test_leaving_elm327_live_does_not_enable_transmission(dialog):
    """La casilla de OBD desmarca «solo lectura»; al cambiar de interfaz no puede quedarse así."""
    choose(dialog, "elm327")
    dialog.elm_live.setChecked(True)
    choose(dialog, "pcan")
    assert dialog.read_only.isChecked() and dialog.config().read_only


def test_live_is_not_saved_in_any_setting(dialog):
    choose(dialog, "elm327")
    dialog.channel.setText("COM9")
    dialog._save_settings()
    before = dict(dialog.settings)
    dialog.elm_live.setChecked(True)
    dialog._save_settings()
    assert dict(dialog.settings) == before
    assert before["conn/read_only"] == "true"


def test_live_only_applies_to_hardware(dialog):
    choose(dialog, "elm327")
    dialog.elm_live.setChecked(True)
    dialog.kind.setCurrentIndex(dialog.kind.findData(SourceKind.SIMULATOR))
    assert dialog.config().extra == {}


def test_live_box_starts_unchecked_even_if_settings_say_otherwise(dialog):
    dialog.settings.update({"conn/interface": "elm327", "conn/kind": 1, "conn/read_only": "false",
                            "conn/elm_live": "true", "conn/obd_live": "true"})
    dialog._load_settings()
    assert dialog.iface.currentData() == "elm327"
    assert not dialog.elm_live.isChecked() and dialog.read_only.isChecked()
