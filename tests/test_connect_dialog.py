"""El diálogo de conexión debe abrir exactamente la fuente elegida."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMessageBox

from reversecan.core.sources import (
    HardwareSource,
    LogFileSource,
    SimulatorSource,
    SourceConfig,
    SourceKind,
    create_source,
)
from reversecan.ui.dialogs import ConnectDialog


@pytest.mark.parametrize(
    ("kind", "cls"),
    [(SourceKind.SIMULATOR, SimulatorSource), (SourceKind.LOGFILE, LogFileSource), (SourceKind.HARDWARE, HardwareSource)],
)
def test_dialog_creates_the_chosen_source(qtbot, kind, cls):
    """Qt devuelve el enumerado como texto: elegir el simulador o un log no puede acabar abriendo el hardware."""
    dlg = ConnectDialog(None, kind)
    qtbot.addWidget(dlg)
    config = dlg.config()
    assert config.kind is kind
    assert type(create_source(config)) is cls


def test_kind_can_be_given_as_text():
    assert SourceConfig(kind="logfile").kind is SourceKind.LOGFILE
    with pytest.raises(ValueError):
        SourceConfig(kind="otra")


def test_dialog_asks_for_the_log_file(qtbot, monkeypatch):
    dlg = ConnectDialog(None, SourceKind.LOGFILE)
    qtbot.addWidget(dlg)
    dlg.log_path.setText("")
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: shown.append(a[1]))
    dlg._accept()
    assert shown == ["Falta el fichero"] and not dlg.result()
