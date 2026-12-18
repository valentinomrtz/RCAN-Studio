"""Diálogo «Identificar con referencia»: qué señal del bus es la velocidad (u otra magnitud) y su escala.

La referencia es una magnitud medida por otro medio: un CSV (GPS del móvil, lector OBD-II, otro
registrador) o una curva ya graficada. El cálculo está en :mod:`reversecan.core.meaning`.
"""

from __future__ import annotations

from math import floor, log10

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.autodbc import dbc_args
from ..core.meaning import Match, candidates_from_store, find_signal, guess_time_column, read_csv_columns
from ..core.store import MessageStore
from .theme import mono_font

COLUMNS = ("Señal (ID · LSB, bits)", "r", "R²", "Factor", "Offset", "Retardo (s)")
SAME_CLOCK, START_ALIGNED = 0, 1


def nice(value: float, digits: int = 5) -> float:
    """Redondea a ``digits`` cifras significativas (factores tipo 0.0099998 → 0.01)."""
    if value == 0 or not np.isfinite(value):
        return 0.0
    return round(value, -int(floor(log10(abs(value)))) + digits - 1)


class ReferenceDialog(QDialog):
    createRequested = Signal(object, int, dict)  # (key, dlc, valores para add_signal)

    def __init__(self, store: MessageStore, series_provider=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Identificar con referencia")
        self.resize(900, 600)
        self.store = store
        self.series_provider = series_provider
        self.columns: dict[str, np.ndarray] = {}
        self.matches: list[Match] = []

        intro = QLabel(
            "Busca qué señal del bus representa una magnitud que conoces por otro medio (la velocidad del GPS "
            "del móvil, un lector OBD-II, otro registrador…) y calcula su factor y offset. Graba conduciendo "
            "con las dos cosas a la vez: cuanto más varíe la magnitud, más claro el resultado."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)

        self.rb_csv = QRadioButton("Fichero CSV")
        self.rb_curve = QRadioButton("Curva de la gráfica")
        self.rb_csv.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.rb_csv)
        group.addButton(self.rb_curve)
        self.path = QLineEdit()
        self.path.setPlaceholderText("CSV con una columna de tiempo y otra con la magnitud")
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        self.time_col = QComboBox()
        self.value_col = QComboBox()
        self.time_unit = QComboBox()
        self.time_unit.addItems(["s", "ms"])
        self.clock = QComboBox()
        self.clock.addItems(["Mismo reloj que la captura", "El CSV empezó a la vez que la captura"])
        self.max_offset = QDoubleSpinBox()
        self.max_offset.setRange(0, 600)
        self.max_offset.setValue(60)
        self.max_offset.setSuffix(" s")
        self.max_offset.setToolTip("Desfase máximo de reloj que se busca automáticamente (0 = no buscar)")
        self.curve = QComboBox()
        self.curve.setPlaceholderText("Grafica antes una serie")

        grid = QGridLayout()
        grid.addWidget(self.rb_csv, 0, 0)
        grid.addWidget(self.path, 0, 1, 1, 4)
        grid.addWidget(browse, 0, 5)
        grid.addWidget(QLabel("Tiempo"), 1, 0, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.time_col, 1, 1)
        grid.addWidget(self.time_unit, 1, 2)
        grid.addWidget(QLabel("Magnitud"), 1, 3, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.value_col, 1, 4, 1, 2)
        grid.addWidget(QLabel("Reloj"), 2, 0, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.clock, 2, 1, 1, 2)
        grid.addWidget(QLabel("Desfase máx."), 2, 3, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.max_offset, 2, 4)
        grid.addWidget(self.rb_curve, 3, 0)
        grid.addWidget(self.curve, 3, 1, 1, 4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(4, 1)

        self.btn_find = QPushButton("Buscar")
        self.btn_find.setObjectName("primary")
        self.btn_find.clicked.connect(self.find)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(self.btn_find)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_select)

        self.name = QLineEdit("SPEED")
        self.unit = QLineEdit()
        self.unit.setPlaceholderText("km/h, rpm, deg…")
        self.unit.setMaximumWidth(120)
        self.btn_create = QPushButton("Crear señal en el DBC")
        self.btn_create.setEnabled(False)
        self.btn_create.clicked.connect(self._create)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Nombre"))
        bottom.addWidget(self.name, 1)
        bottom.addWidget(QLabel("Unidad"))
        bottom.addWidget(self.unit)
        bottom.addWidget(self.btn_create)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(grid)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self.reload_curves()

    # ------------------------------------------------------------- entrada
    def reload_curves(self) -> None:
        self.curve.clear()
        series = self.series_provider() if self.series_provider else {}
        self.curve.addItems(list(series))
        if not series:
            self.rb_curve.setEnabled(False)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Referencia", self.path.text(), "CSV (*.csv *.txt);;Todos (*)")
        if path:
            self.load_csv(path)

    def load_csv(self, path: str) -> None:
        self.path.setText(path)
        try:
            self.columns = read_csv_columns(path)
        except OSError as exc:
            QMessageBox.warning(self, "Referencia", f"No se pudo leer el fichero:\n{exc}")
            return
        names = list(self.columns)
        for combo in (self.time_col, self.value_col):
            combo.clear()
            combo.addItems(names)
        tcol = guess_time_column(self.columns)
        if tcol:
            self.time_col.setCurrentText(tcol)
            self.value_col.setCurrentText(next((n for n in names if n != tcol), tcol))
            t = self.columns[tcol]
            self.time_unit.setCurrentText("ms" if np.nanmedian(np.diff(t)) > 5 else "s")
            # Tiempo absoluto (Unix) en ambos lados → mismo reloj; si no, se alinean los inicios.
            t0 = np.nanmin(t) / (1000 if self.time_unit.currentText() == "ms" else 1)
            same = t0 > 1e9 and (self.store.t0 or 0) > 1e9
            self.clock.setCurrentIndex(SAME_CLOCK if same else START_ALIGNED)
        self.rb_csv.setChecked(True)
        self.status.setText(f"{len(names)} columnas numéricas, {len(next(iter(self.columns.values()), []))} filas.")

    def _reference(self) -> tuple[np.ndarray, np.ndarray, str] | None:
        if self.rb_curve.isChecked():
            series = self.series_provider() if self.series_provider else {}
            ref = series.get(self.curve.currentText())
            if ref is None:
                return None
            return np.asarray(ref[0], float), np.asarray(ref[1], float), self.curve.currentText()
        if not self.columns or self.time_col.currentText() not in self.columns:
            return None
        t = self.columns[self.time_col.currentText()].copy()
        y = self.columns[self.value_col.currentText()].copy()
        if self.time_unit.currentText() == "ms":
            t /= 1000.0
        ok = ~(np.isnan(t) | np.isnan(y))
        t, y = t[ok], y[ok]
        if t.size and self.clock.currentIndex() == START_ALIGNED:
            t = t - t.min() + (self.store.t0 or 0.0)
        return t, y, self.value_col.currentText()

    # ------------------------------------------------------------- cálculo
    def find(self) -> None:
        ref = self._reference()
        if ref is None or ref[0].size < 10:
            self.status.setText("Elige un CSV con tiempo y magnitud, o una curva con datos suficientes.")
            return
        t, y, label = ref
        if np.ptp(y) == 0:
            self.status.setText(f"«{label}» no varía: así no se puede identificar nada.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            cands = candidates_from_store(self.store)
            max_off = self.max_offset.value() if self.rb_csv.isChecked() else 0.0
            self.matches, offset = find_signal(cands, t, y, max_offset=max_off)
        except ValueError as exc:
            QApplication.restoreOverrideCursor()
            self.status.setText(str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._fill()
        if not self.matches:
            self.status.setText(f"Ninguna de las {len(cands)} señales candidatas se parece a «{label}» (|r| < 0,5). "
                                "¿Se solapan en el tiempo la captura y la referencia?")
            return
        best = self.matches[0]
        clock = f" Desfase de reloj estimado: {offset:+.1f} s." if self.rb_csv.isChecked() and max_off else ""
        quality = "clara" if best.r2 >= 0.9 else "probable" if best.r2 >= 0.6 else "dudosa"
        self.status.setText(f"{len(cands)} candidatas analizadas. Mejor coincidencia {quality} "
                            f"(R² = {best.r2:.2f}).{clock}")
        if not self.name.text().strip() or self.name.text() == "SPEED":
            self.name.setText(_identifier(label) or "SPEED")
        self.table.selectRow(0)

    def _fill(self) -> None:
        mono = mono_font()
        self.table.setRowCount(len(self.matches))
        for row, m in enumerate(self.matches):
            cells = [m.candidate.label, f"{m.r:+.3f}", f"{m.r2:.3f}", f"{nice(m.scale):g}", f"{nice(m.offset, 4):g}",
                     f"{m.lag:+.2f}"]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setFont(mono)
                if col:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)

    def _selected(self) -> Match | None:
        rows = self.table.selectionModel().selectedRows()
        return self.matches[rows[0].row()] if rows and rows[0].row() < len(self.matches) else None

    def _on_select(self) -> None:
        self.btn_create.setEnabled(self._selected() is not None)

    def _create(self) -> None:
        m = self._selected()
        if m is None or m.candidate.signal is None:
            return
        stats = self.store.messages.get(m.candidate.key)
        dlc = stats.dlc if stats is not None else 8
        values = {"name": self.name.text().strip(), **dbc_args(m.candidate.signal), "scale": nice(m.scale),
                  "offset": nice(m.offset, 4), "unit": self.unit.text().strip()}
        self.createRequested.emit(m.candidate.key, dlc, values)


def _identifier(label: str) -> str:
    """«Velocidad (km/h)» → «VELOCIDAD»: nombre válido para el DBC."""
    import re
    import unicodedata

    base = unicodedata.normalize("NFKD", label.split("(")[0]).encode("ascii", "ignore").decode()
    name = re.sub(r"\W+", "_", base).strip("_").upper()
    return name if name.isidentifier() else ""
