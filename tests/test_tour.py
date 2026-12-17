"""La guía paso a paso recorre todos los pasos sobre la ventana real y queda marcada como vista."""

from __future__ import annotations

import pytest

pytest.importorskip("pytestqt")


@pytest.fixture()
def window(qtbot, qapp):
    from PySide6.QtCore import QSettings

    qapp.setOrganizationName("reversecan-tests")
    qapp.setApplicationName("tour")
    QSettings().clear()
    from reversecan.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1400, 850)
    win.show()
    yield win
    win.disconnect_source()
    QSettings().clear()


def test_tour_walks_all_steps_and_is_remembered(window, qtbot):
    from reversecan.ui.tour import tour_seen

    assert not tour_seen()
    window.start_tour()
    tour = window.tour
    assert tour is not None and tour.card.isVisible()
    for _ in range(len(tour.steps) - 1):
        step = tour.steps[tour.index]
        if step.action is not None:
            tour._do_action()
            if step.done is not None:
                qtbot.waitUntil(step.done, timeout=3000)
        assert window.rect().contains(tour.card.geometry())
        tour._next()
    tour._next()  # «Terminar»
    assert window.tour is None and tour_seen()
