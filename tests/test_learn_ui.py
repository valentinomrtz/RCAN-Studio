"""El asistente «Asignar funciones» detecta el freno del simulador y crea la señal en el DBC."""

from __future__ import annotations

import pytest

pytest.importorskip("pytestqt")


def test_learn_dialog_assigns_brake(qtbot, qapp):
    from PySide6.QtCore import QSettings

    qapp.setOrganizationName("reversecan-tests")
    qapp.setApplicationName("learn")
    QSettings().clear()
    from reversecan.core.learn import LearnPhase
    from reversecan.core.simulator import SimulatorClock, VehicleSimulator
    from reversecan.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    clock = SimulatorClock(VehicleSimulator(seed=4), 0.0)

    def feed(until: float) -> None:
        while win.store.latest_ts + 0.2 <= until or win.store.t0 is None:
            new = win.store.ingest(clock.advance((win.store.latest_ts if win.store.t0 is not None else 0) + 0.2))
            win.msg_model.add_keys(new)
            if dlg.session is not None and dlg.session.phase is not LearnPhase.DETECTED:
                dlg._tick()

    win.open_learn()
    dlg = win.learn_dialog
    feed(30.0)
    dlg.functions.setCurrentRow(0)  # «Freno»
    assert dlg.current_function() == "Freno"
    dlg.start()
    feed(62.0)
    assert dlg.session.phase is LearnPhase.DETECTED
    assert dlg.btn_assign.isEnabled()
    dlg._assign()
    # Señal creada en el DBC con la posición del pedal (B1 bit 4 → start 12, 1 bit) y nota en el ID
    assert win.db is not None
    assert "Freno" in win.db.signal_names((0x2C1, False))
    assert win.db.decode_numeric((0x2C1, False), bytes([0, 0x10, 0, 0]))["Freno"] == 1
    assert win.notes[(0x2C1, False)] == "Freno"
    from reversecan.ui.learn_dialog import ROLE_ASSIGNED

    assert dlg.functions.item(0).data(ROLE_ASSIGNED)  # marcada como asignada
    win.db.modified = False  # evita el diálogo «¿guardar DBC?» al cerrar
    win.close()
    QSettings().clear()
