"""Estadísticas del bus al estilo de Vector CAN Statistics / PCAN Bus Load.

Filas por magnitud y columnas Actual · Mín · Máx · Media, actualizadas cada segundo.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .theme import C, mono_font

ROWS = (
    ("busload", "Carga del bus", "%"),
    ("std_rate", "Tramas STD", "fr/s"),
    ("ext_rate", "Tramas EXT", "fr/s"),
    ("err_rate", "Tramas de error", "fr/s"),
    ("rtr_rate", "Tramas remotas", "fr/s"),
    ("ids", "IDs activos", ""),
)
TOTALS = (("std_total", "Total STD"), ("ext_total", "Total EXT"), ("err_total", "Total errores"), ("rtr_total", "Total remotas"))


class _Acc:
    __slots__ = ("cur", "min", "max", "sum", "n")

    def __init__(self):
        self.cur = 0.0
        self.min = float("inf")
        self.max = 0.0
        self.sum = 0.0
        self.n = 0

    def add(self, v: float) -> None:
        self.cur = v
        self.min = min(self.min, v)
        self.max = max(self.max, v)
        self.sum += v
        self.n += 1


class BusStatistics(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._acc = {key: _Acc() for key, _, _ in ROWS}
        self._totals = {key: 0 for key, _ in TOTALS}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.table = QTableWidget(len(ROWS) + len(TOTALS), 5)
        self.table.setHorizontalHeaderLabels(["Magnitud", "Actual", "Mín", "Máx", "Media"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        mono = mono_font(9)
        for r in range(self.table.rowCount()):
            for c in range(5):
                item = QTableWidgetItem("")
                if c:
                    item.setFont(mono)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        for r, (_, label, unit) in enumerate(ROWS):
            self.table.item(r, 0).setText(f"{label} [{unit}]" if unit else label)
        for i, (_, label) in enumerate(TOTALS):
            self.table.item(len(ROWS) + i, 0).setText(label)
        lay.addWidget(self.table, 1)
        foot = QFrame()
        foot.setObjectName("footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(8, 2, 8, 2)
        self.state = QLabel("Estado: —")
        fl.addWidget(self.state, 1)
        reset = QPushButton("Reiniciar")
        reset.clicked.connect(self.reset)
        fl.addWidget(reset)
        lay.addWidget(foot)

    def reset(self) -> None:
        self._acc = {key: _Acc() for key, _, _ in ROWS}
        self._totals = {key: 0 for key, _ in TOTALS}
        self._render()

    def update_second(self, values: dict[str, float], totals: dict[str, int], state: str, state_ok: bool) -> None:
        for key, _, _ in ROWS:
            if key in values:
                self._acc[key].add(values[key])
        self._totals.update(totals)
        self.state.setText(f"Estado: {state}")
        self.state.setStyleSheet("" if state_ok else f"color:{C.DANGER};")
        self._render()

    def _render(self) -> None:
        for r, (key, _, unit) in enumerate(ROWS):
            acc = self._acc[key]
            fmt = "{:.1f}" if unit == "%" else "{:,.0f}"

            def f(v: float, fmt=fmt) -> str:
                return fmt.format(v).replace(",", ".")

            cells = (
                (f(acc.cur), f(acc.min), f(acc.max), f(acc.sum / acc.n)) if acc.n else ("—", "—", "—", "—")
            )
            for c, text in enumerate(cells, start=1):
                self.table.item(r, c).setText(text)
        for i, (key, _) in enumerate(TOTALS):
            self.table.item(len(ROWS) + i, 1).setText(f"{self._totals[key]:,}".replace(",", "."))
