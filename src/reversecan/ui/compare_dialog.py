"""Diálogo "Comparar capturas": qué IDs, bits y ciclos difieren entre una captura de referencia y otra con la acción."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.compare import STATUS_ONLY_A, STATUS_ONLY_B, ComparisonResult, compare_files, format_bits
from .dialogs import LOG_FILTER
from .theme import C, mono_font

COLUMNS = ("ID", "Estado", "Tramas A", "Tramas B", "Ciclo A (ms)", "Ciclo B (ms)", "Bits nuevos en B", "Resumen")
_ROLE_KEY = Qt.ItemDataRole.UserRole


class _NumItem(QTableWidgetItem):
    """Celda numérica que ordena por valor."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a, b = self.data(Qt.ItemDataRole.UserRole + 1), other.data(Qt.ItemDataRole.UserRole + 1)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return super().__lt__(other)


class CompareDialog(QDialog):
    idActivated = Signal(int, bool)  # (arbitration_id, is_extended)

    def __init__(self, parent: QWidget | None = None, path_a: str = "", path_b: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Comparar capturas")
        self.resize(1000, 560)
        self.result: ComparisonResult | None = None

        intro = QLabel(
            "Elige una captura de referencia (reposo) y otra con la acción (p. ej. pisar el freno). "
            "Se listan los IDs y bits que solo cambian en B."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)

        self.edit_a = QLineEdit(path_a)
        self.edit_b = QLineEdit(path_b)
        self.ignore_counters = QCheckBox("Ignorar contadores y checksums")
        self.ignore_counters.setChecked(True)
        self.btn_compare = QPushButton("Comparar")
        self.btn_compare.setObjectName("primary")
        self.btn_compare.clicked.connect(self.compare)
        self.btn_copy = QPushButton("Copiar informe")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self.copy_report)

        self.status = QLabel("")
        self.status.setObjectName("muted")

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self._on_double_click)

        bottom = QHBoxLayout()
        bottom.addWidget(self.ignore_counters)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_compare)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(self._picker("Referencia (reposo)", self.edit_a))
        layout.addLayout(self._picker("Con la acción", self.edit_b))
        layout.addLayout(bottom)
        layout.addWidget(self.status)
        layout.addWidget(self.table, 1)

    # ------------------------------------------------------------------ UI
    def _picker(self, label: str, edit: QLineEdit) -> QHBoxLayout:
        row = QHBoxLayout()
        caption = QLabel(label)
        caption.setMinimumWidth(130)
        browse = QPushButton("Examinar…")
        browse.clicked.connect(lambda: self._browse(edit, label))
        row.addWidget(caption)
        row.addWidget(edit, 1)
        row.addWidget(browse)
        return row

    def _browse(self, edit: QLineEdit, label: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, label, edit.text(), LOG_FILTER)
        if path:
            edit.setText(path)

    # ------------------------------------------------------------- acciones
    def compare(self) -> None:
        path_a, path_b = self.edit_a.text().strip(), self.edit_b.text().strip()
        if not path_a or not path_b:
            self.status.setText("Selecciona las dos capturas.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = compare_files(path_a, path_b, self.ignore_counters.isChecked())
        except Exception as exc:  # noqa: BLE001 - se muestra al usuario
            QApplication.restoreOverrideCursor()
            self.status.setText("Error al comparar.")
            QMessageBox.warning(self, "Comparar capturas", f"No se pudo comparar:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.result = result
        self._fill(result)
        self.btn_copy.setEnabled(True)
        self.status.setText(
            f"A: {result.frames_a} tramas / {result.ids_a} IDs  |  B: {result.frames_b} tramas / {result.ids_b} IDs  |  "
            f"solo B: {len(result.only_b)}  solo A: {len(result.only_a)}  con diferencias: {len(result.relevant)}"
        )

    def _fill(self, result: ComparisonResult) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(result.diffs))
        mono = mono_font()
        for row, d in enumerate(result.diffs):
            cells = [
                QTableWidgetItem(d.id_text),
                QTableWidgetItem(d.status),
                self._num(d.count_a, str(d.count_a)),
                self._num(d.count_b, str(d.count_b)),
                self._num(d.period_a, f"{d.period_a:.1f}" if d.period_a else "—"),
                self._num(d.period_b, f"{d.period_b:.1f}" if d.period_b else "—"),
                QTableWidgetItem(format_bits(d.bits_only_b)),
                QTableWidgetItem(d.summary),
            ]
            cells[0].setFont(mono)
            cells[6].setFont(mono)
            cells[0].setData(_ROLE_KEY, (d.arbitration_id, d.is_extended))
            if d.status == STATUS_ONLY_B:
                cells[1].setForeground(QBrush(QColor(C.OK)))
            elif d.status == STATUS_ONLY_A:
                cells[1].setForeground(QBrush(QColor(C.WARN)))
            if d.period_changed:
                cells[5].setForeground(QBrush(QColor(C.WARN)))
            for col, item in enumerate(cells):
                self.table.setItem(row, col, item)
        self.table.setSortingEnabled(True)

    @staticmethod
    def _num(value: float, text: str) -> QTableWidgetItem:
        item = _NumItem(text)
        item.setData(Qt.ItemDataRole.UserRole + 1, value)
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return item

    def _on_double_click(self, row: int, _column: int = 0) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        arb_id, is_ext = item.data(_ROLE_KEY)
        self.idActivated.emit(int(arb_id), bool(is_ext))

    def copy_report(self) -> None:
        if self.result is not None:
            QGuiApplication.clipboard().setText(self.result.to_text())
