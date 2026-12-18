"""Diálogo «Diagnóstico»: ISO-TP, UDS y OBD-II reensamblados y traducidos a partir de la captura."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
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

from ..core.diag import DiagReport, analyze, frames_from_store
from ..core.store import MessageStore
from .theme import C, mono_font

COLUMNS = ("Tiempo (s)", "ID", "Sentido", "Servicio", "Detalle")


class DiagDialog(QDialog):
    referenceRequested = Signal()  # abrir «Identificar con referencia» con las series OBD-II

    def __init__(self, store: MessageStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Diagnóstico (ISO-TP · UDS · OBD-II)")
        self.resize(1000, 560)
        self.store = store
        self.report = DiagReport()

        intro = QLabel(
            "Traduce lo que una herramienta de diagnóstico (lector OBD-II, VCDS, Techstream…) y el coche se dicen "
            "durante la captura. Solo escucha: no envía nada al bus. Las magnitudes OBD-II que aparezcan (velocidad, "
            "RPM, temperaturas…) sirven de referencia para encontrar la señal equivalente en el CAN del coche."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)

        btn_refresh = QPushButton("Actualizar")
        btn_refresh.clicked.connect(self.refresh)
        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.clicked.connect(self.copy)
        self.btn_ref = QPushButton("Usar OBD-II como referencia…")
        self.btn_ref.setObjectName("primary")
        self.btn_ref.clicked.connect(self.referenceRequested.emit)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(btn_refresh)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_ref)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.summary)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        self.report = analyze(frames_from_store(self.store))
        r = self.report
        self.summary.setText(r.summary() + ("" if r.messages else
                             " Conecta un lector OBD-II o una herramienta de diagnóstico mientras grabas."))
        t0 = self.store.t0 or 0.0
        mono = mono_font()
        self.table.setRowCount(len(r.messages))
        for row, m in enumerate(r.messages):
            cells = [f"{m.timestamp - t0:.3f}", m.id_text, "respuesta" if m.response else "petición", m.service,
                     m.detail]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (0, 1):
                    item.setFont(mono)
                if col == 3 and m.service == "Respuesta negativa":
                    item.setForeground(QBrush(QColor(C.WARN)))
                self.table.setItem(row, col, item)
        self.btn_ref.setEnabled(bool(r.series))
        self.btn_copy.setEnabled(bool(r.messages))

    def copy(self) -> None:
        t0 = self.store.t0 or 0.0
        lines = [self.report.summary(), ""]
        lines += [f"{m.timestamp - t0:10.3f}  {m.id_text:>8}  {'<-' if m.response else '->'}  {m.service}: {m.detail}"
                  for m in self.report.messages]
        QGuiApplication.clipboard().setText("\n".join(lines))
