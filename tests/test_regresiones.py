"""Fallos encontrados al revisar grabador, proyecto e inspector."""

from __future__ import annotations

import json

import pytest

from reversecan.core.frame import CanFrame
from reversecan.core.obd_live import obd_database
from reversecan.core.project import Project
from reversecan.core.sources import Recorder, SourceConfig, load_recording
from reversecan.core.store import MessageStore
from reversecan.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    yield window
    window.disconnect_source()


def record_in(window, path):
    window.recorder = Recorder(str(path))
    window._rec_err0 = window.source.error_frames if window.source else 0


def test_bus_errors_survive_a_disconnection_while_recording(window, tmp_path):
    path = tmp_path / "cap.asc"
    window.start_source(SourceConfig())
    window.source.error_frames = 5  # anteriores a la grabación
    record_in(window, path)
    window.source.error_frames = 12
    window.disconnect_source()
    window.start_source(SourceConfig())  # otra fuente, con su contador a cero
    window.source.error_frames = 3
    window.toggle_record(False)
    assert json.loads((tmp_path / "cap.asc.json").read_text(encoding="utf-8"))["error_frames"] == 7 + 3


def test_trc_refuses_can_fd_instead_of_losing_it(tmp_path):
    """python-can descarta las tramas FD al escribir .trc y el grabador las contaba como guardadas."""
    path = tmp_path / "cap.trc"
    rec = Recorder(str(path))
    rec.write([CanFrame(1.0, 0x100, b"\x01")])
    with pytest.raises(ValueError, match="FD"):
        rec.write([CanFrame(1.1, 0x101, bytes(12), is_fd=True)])
    rec.close()
    assert rec.count == len(load_recording(path)[0]) == 1


@pytest.mark.parametrize(
    "data",
    [{"version": None}, {"recordings": None}, {"notes": ["x"]}, {"plotted": 3}, {"source": [1]}, {"did_values": 1}],
)
def test_damaged_project_is_a_clear_error(tmp_path, data):
    path = tmp_path / "p.rcproj"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):  # lo que la ventana sabe mostrar
        Project.load(path)


def test_held_multiplexed_values_do_not_leak_to_another_capture(window):
    """Al limpiar, el nuevo MessageStats puede ocupar la misma dirección de memoria que el anterior."""
    key = (0x7E8, False)
    window._install_db(obd_database())

    def shown(frame):
        store = MessageStore()
        store.ingest([frame])
        window.inspector._hold_multiplexed(store.messages[key])
        return set(window.inspector._held)

    shown(CanFrame(100.0, 0x7E8, bytes.fromhex("04410C1900AAAAAA")))
    for _ in range(20):
        names = shown(CanFrame(1.0, 0x7E8, bytes.fromhex("03410D32AAAAAAAA")))
        assert names == {"PID", "Velocidad"}
