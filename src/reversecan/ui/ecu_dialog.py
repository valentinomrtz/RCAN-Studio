"""Diálogo «Mapa de ECUs»: grupos de IDs que comparten el reloj de una misma unidad de control."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.ecu_map import EcuGroup, estimates_from_store, group
from ..core.frame import format_id
from ..core.store import MessageStore
from .theme import mono_font

COLUMNS = ("ECU", "Deriva del reloj", "IDs", "Mensajes")
MIN_SECONDS = 60.0


class EcuDialog(QDialog):
    notesRequested = Signal(object)  # {clave: "ECU n"}

    def __init__(self, store: MessageStore, name_of, parent: QWidget | None = None):
        """``name_of(key)`` devuelve el nombre del DBC o la nota del ID (o vacío)."""
        super().__init__(parent)
        self.setWindowTitle("Mapa de ECUs")
        self.resize(900, 520)
        self.store = store
        self.name_of = name_of
        self.groups: list[EcuGroup] = []

        intro = QLabel(
            "Agrupa los IDs periódicos por la unidad de control que los envía. Cada ECU temporiza sus mensajes con "
            "su propio oscilador, que se desvía unas ppm del nominal; los IDs de una misma ECU comparten esa "
            "deriva (método de CIDS/CANvas). Sirve para saber qué mensajes vienen del motor, del ABS, de la "
            "dirección… y para detectar una ECU nueva o suplantada. Cuanto más larga la captura, más fino: "
            "unos minutos bastan."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.status = QLabel("")
        self.status.setWordWrap(True)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)

        btn_refresh = QPushButton("Recalcular")
        btn_refresh.clicked.connect(self.refresh)
        self.btn_notes = QPushButton("Anotar «ECU n» en las notas")
        self.btn_notes.setToolTip("Añade el grupo a la nota de cada ID (solo grupos de 2 o más IDs)")
        self.btn_notes.clicked.connect(self._emit_notes)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(btn_refresh)
        bottom.addWidget(self.btn_notes)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.status)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        estimates = estimates_from_store(self.store)
        self.groups = group(estimates)
        span = (self.store.latest_ts - self.store.t0) if self.store.t0 is not None else 0.0
        multi = [g for g in self.groups if len(g.members) > 1]
        text = (f"{len(estimates)} IDs periódicos en {len(self.groups)} grupos "
                f"({len(multi)} con varios IDs), sobre {span / 60:.1f} min de captura.")
        if span < MIN_SECONDS:
            text += " Captura corta: graba al menos un par de minutos para separar bien las ECUs."
        self.status.setText(text)
        mono = mono_font()
        self.table.setRowCount(len(self.groups))
        for row, g in enumerate(self.groups):
            ids = ", ".join(format_id(*k) for k in g.keys)
            names = ", ".join(n for n in (self.name_of(k) for k in g.keys) if n)
            cells = [f"ECU {row + 1}", f"{g.skew_ppm:+.1f} ppm", ids, names]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (1, 2):
                    item.setFont(mono)
                if col == 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        self.table.resizeRowsToContents()
        self.btn_notes.setEnabled(bool(multi))

    def _emit_notes(self) -> None:
        labels = {k: f"ECU {i + 1}" for i, g in enumerate(self.groups) if len(g.members) > 1 for k in g.keys}
        if labels:
            self.notesRequested.emit(labels)
