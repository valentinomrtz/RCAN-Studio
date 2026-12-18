"""Diálogo «Diagnóstico»: ISO-TP, UDS y OBD-II reensamblados y traducidos a partir de la captura."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.diag import DIDS, DiagMessage, DiagReport, analyze, frames_from_store
from ..core.did_formula import DidNotes
from ..core.store import MessageStore
from .theme import C, mono_font

COLUMNS = ("Tiempo (s)", "ID", "Sentido", "Servicio", "Detalle")


class AnnotateDialog(QDialog):
    """Valor que mostraba la herramienta de diagnóstico para una respuesta concreta."""

    def __init__(self, message: DiagMessage, name: str, unit: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Anotar valor")
        info = QLabel(f"{message.id_text} · DID 0x{message.did:04X} = {message.value.hex(' ').upper()}\n"
                      "Escribe el valor que mostraba la herramienta de diagnóstico en ese momento.")
        info.setWordWrap(True)
        self.value = QLineEdit()
        self.value.setPlaceholderText("p. ej. 87,5")
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("Temperatura del aceite")
        self.unit = QLineEdit(unit)
        self.unit.setPlaceholderText("°C")
        form = QFormLayout()
        form.addRow("Valor", self.value)
        form.addRow("Nombre", self.name)
        form.addRow("Unidad", self.unit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def number(self) -> float | None:
        try:
            return float(self.value.text().strip().replace(",", "."))
        except ValueError:
            return None


class DiagDialog(QDialog):
    referenceRequested = Signal()  # abrir «Identificar con referencia» con las series OBD-II
    notesChanged = Signal()

    def __init__(self, store: MessageStore, did_notes: DidNotes | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Diagnóstico (ISO-TP · UDS · OBD-II)")
        self.resize(1000, 560)
        self.store = store
        self.did_notes = did_notes if did_notes is not None else DidNotes()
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
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda *_: self.annotate())

        self.formulas = QLabel("")
        self.formulas.setObjectName("muted")
        self.formulas.setWordWrap(True)
        self.formulas.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.btn_note = QPushButton("Anotar valor…")
        self.btn_note.setToolTip("Para un DID del fabricante: el valor que mostraba la herramienta → fórmula")
        self.btn_note.setEnabled(False)
        self.btn_note.clicked.connect(self.annotate)
        btn_refresh = QPushButton("Actualizar")
        btn_refresh.clicked.connect(self.refresh)
        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.clicked.connect(self.copy)
        self.btn_ref = QPushButton("Usar OBD-II como referencia…")
        self.btn_ref.setObjectName("primary")
        self.btn_ref.clicked.connect(self.referenceRequested.emit)
        bottom = QHBoxLayout()
        bottom.addWidget(self.btn_note)
        bottom.addStretch(1)
        bottom.addWidget(btn_refresh)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_ref)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.summary)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.formulas)
        layout.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        self.report = analyze(frames_from_store(self.store), self.did_notes)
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
        lines = self.did_notes.describe()
        self.formulas.setText("Fórmulas de DID: " + " · ".join(lines) if lines else
                              "DID del fabricante: selecciona una respuesta «Leer dato (DID)» y anota el valor que "
                              "mostraba la herramienta; con 3 valores distintos la aplicación deduce la fórmula.")

    def _selected(self) -> DiagMessage | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self.report.messages):
            return None
        return self.report.messages[rows[0].row()]

    def _on_select(self) -> None:
        m = self._selected()
        self.btn_note.setEnabled(m is not None and m.did is not None and bool(m.value))

    def annotate(self) -> None:
        m = self._selected()
        if m is None or m.did is None or not m.value:
            return
        k = (m.key, m.did)
        dlg = AnnotateDialog(m, self.did_notes.names.get(k) or DIDS.get(m.did, ""), self.did_notes.units.get(k, ""), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        value = dlg.number()
        if value is None:
            return
        row = self.table.currentRow()
        self.did_notes.add(m.key, m.did, m.value, value, dlg.name.text().strip(), dlg.unit.text().strip())
        self.notesChanged.emit()
        self.refresh()
        self.table.selectRow(row)

    def copy(self) -> None:
        t0 = self.store.t0 or 0.0
        lines = [self.report.summary(), ""]
        lines += [f"{m.timestamp - t0:10.3f}  {m.id_text:>8}  {'<-' if m.response else '->'}  {m.service}: {m.detail}"
                  for m in self.report.messages]
        QGuiApplication.clipboard().setText("\n".join(lines))
