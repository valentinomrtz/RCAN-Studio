"""Buscador de señales: estado A frente a B, búsqueda por rango y correlación con una curva.

Referencias: SavvyCAN (Range State, Find Signal) y Cabana. Todo trabaja sobre el histórico que ya
guarda el ``MessageStore`` (las últimas tramas de cada ID), así que no hace falta grabar aparte.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.finder import compare_states, correlate, find_in_range, refine
from ..core.frame import format_id
from ..core.store import MessageStore
from .theme import C, mono_font

FIELD_LABEL = {"byte": "byte", "u16le": "16 bit LE", "u16be": "16 bit BE", "bit": "bit", "id": "ID nuevo"}


def _item(text: str, mono: bool = False, right: bool = False, data=None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if mono:
        it.setFont(mono_font(9))
    if right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if data is not None:
        it.setData(Qt.ItemDataRole.UserRole, data)
    return it


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(20)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    return t


class FinderPanel(QWidget):
    """Panel con tres herramientas. Emite ``showField(key, byte_index)`` para ir al ID y graficar."""

    showField = Signal(object, int)

    def __init__(self, store: MessageStore, series_provider=None, parent=None):
        super().__init__(parent)
        self.store = store
        self._series_provider = series_provider  # callable -> {etiqueta: (ts, ys)} de la gráfica
        self._state_a: tuple[float, float] | None = None
        self._state_b: tuple[float, float] | None = None
        self._capturing: str | None = None
        self._capture_start = 0.0
        self._hits = []

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._build_states(), "Estado A / B")
        tabs.addTab(self._build_range(), "Por valor")
        tabs.addTab(self._build_corr(), "Correlación")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.addWidget(tabs)

    # ============================================================ Estado A / B
    def _build_states(self) -> QWidget:
        w = QWidget()
        help_ = QLabel(
            "1) Con la función en reposo pulsa «Capturar A», espera 2-3 s y vuelve a pulsar. "
            "2) Activa la función (pisa el freno, enciende las luces…) y haz lo mismo con «Capturar B». "
            "3) «Comparar» ordena los bits y bytes que mejor explican la diferencia."
        )
        help_.setObjectName("muted")
        help_.setWordWrap(True)
        self.btn_a = QPushButton("Capturar A")
        self.btn_b = QPushButton("Capturar B")
        for btn, which in ((self.btn_a, "A"), (self.btn_b, "B")):
            btn.setCheckable(True)
            btn.toggled.connect(lambda on, w=which: self._toggle_capture(w, on))
        self.lbl_a = QLabel("A: —")
        self.lbl_b = QLabel("B: —")
        for lbl in (self.lbl_a, self.lbl_b):
            lbl.setObjectName("muted")
        self.btn_compare = QPushButton("Comparar")
        self.btn_compare.setEnabled(False)
        self.btn_compare.clicked.connect(self._compare)
        row = QHBoxLayout()
        for widget in (self.btn_a, self.lbl_a, self.btn_b, self.lbl_b):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.btn_compare)
        self.tbl_states = _table(["ID", "Tipo", "Campo", "A", "B", "Puntuación", "Descripción"])
        self.tbl_states.cellDoubleClicked.connect(lambda r, _c: self._activate(self.tbl_states, r))
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.addWidget(help_)
        lay.addLayout(row)
        lay.addWidget(self.tbl_states, 1)
        return w

    def _toggle_capture(self, which: str, on: bool) -> None:
        other = self.btn_b if which == "A" else self.btn_a
        if on:
            if self.store.t0 is None:
                self._set_checked(which, False)
                return
            other.setEnabled(False)
            self._capturing = which
            self._capture_start = self.store.latest_ts
            (self.lbl_a if which == "A" else self.lbl_b).setText(f"{which}: capturando…")
            return
        other.setEnabled(True)
        if self._capturing != which:
            return
        self._capturing = None
        interval = (self._capture_start, self.store.latest_ts)
        if which == "A":
            self._state_a = interval
        else:
            self._state_b = interval
        label = self.lbl_a if which == "A" else self.lbl_b
        rel = (self.store.relative(interval[0]), self.store.relative(interval[1]))
        label.setText(f"{which}: {rel[0]:.1f}–{rel[1]:.1f} s ({interval[1] - interval[0]:.1f} s)")
        self.btn_compare.setEnabled(self._state_a is not None and self._state_b is not None)

    def _set_checked(self, which: str, on: bool) -> None:
        btn = self.btn_a if which == "A" else self.btn_b
        btn.blockSignals(True)
        btn.setChecked(on)
        btn.blockSignals(False)

    def _compare(self) -> None:
        if self._state_a is None or self._state_b is None:
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            results = compare_states(self.store, self._state_a, self._state_b)
        finally:
            self.unsetCursor()
        t = self.tbl_states
        t.setSortingEnabled(False)
        t.setRowCount(0)
        for c in results:
            r = t.rowCount()
            t.insertRow(r)
            field = "" if c.byte_index < 0 else f"B{c.byte_index}" + (f".{c.bit}" if c.bit is not None else "")
            t.setItem(r, 0, _item(format_id(*c.key), mono=True, data=(c.key, c.byte_index)))
            t.setItem(r, 1, _item(FIELD_LABEL.get(c.kind, c.kind)))
            t.setItem(r, 2, _item(field, mono=True))
            t.setItem(r, 3, _item(f"{c.mean_a:.4g}", mono=True, right=True))
            t.setItem(r, 4, _item(f"{c.mean_b:.4g}", mono=True, right=True))
            score = _item(f"{c.score:.2f}", mono=True, right=True)
            if c.score >= 0.8:
                score.setForeground(_color(C.OK))
            t.setItem(r, 5, score)
            t.setItem(r, 6, _item(c.description))
        if not results:
            t.insertRow(0)
            t.setItem(0, 6, _item("Sin diferencias claras: alarga las capturas o repite la acción de forma más marcada."))

    # ============================================================ Por valor
    def _build_range(self) -> QWidget:
        w = QWidget()
        help_ = QLabel(
            "Como un escáner de memoria: si sabes cuánto vale algo ahora (marcha 3, 50 km/h, 80 °C sin escala), "
            "busca los campos con ese valor. Cambia la magnitud y pulsa «Refinar» hasta que queden pocos."
        )
        help_.setObjectName("muted")
        help_.setWordWrap(True)
        self.lo = QDoubleSpinBox()
        self.hi = QDoubleSpinBox()
        for s in (self.lo, self.hi):
            s.setRange(-1e9, 1e9)
            s.setDecimals(0)
            s.setFixedWidth(100)
        self.hi.setValue(255)
        self.chk_byte = QCheckBox("byte")
        self.chk_u16le = QCheckBox("16 bit LE")
        self.chk_u16be = QCheckBox("16 bit BE")
        for chk in (self.chk_byte, self.chk_u16le, self.chk_u16be):
            chk.setChecked(True)
        btn_find = QPushButton("Buscar")
        btn_find.clicked.connect(self._range_find)
        self.btn_refine = QPushButton("Refinar")
        self.btn_refine.setEnabled(False)
        self.btn_refine.clicked.connect(self._range_refine)
        self.lbl_hits = QLabel("")
        self.lbl_hits.setObjectName("muted")
        row = QHBoxLayout()
        row.addWidget(QLabel("Entre"))
        row.addWidget(self.lo)
        row.addWidget(QLabel("y"))
        row.addWidget(self.hi)
        row.addSpacing(10)
        for chk in (self.chk_byte, self.chk_u16le, self.chk_u16be):
            row.addWidget(chk)
        row.addStretch(1)
        row.addWidget(self.lbl_hits)
        row.addWidget(btn_find)
        row.addWidget(self.btn_refine)
        self.tbl_range = _table(["ID", "Campo", "Valor"])
        self.tbl_range.cellDoubleClicked.connect(lambda r, _c: self._activate(self.tbl_range, r))
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.addWidget(help_)
        lay.addLayout(row)
        lay.addWidget(self.tbl_range, 1)
        return w

    def _fields(self) -> tuple[str, ...]:
        out = [name for name, chk in (("byte", self.chk_byte), ("u16le", self.chk_u16le), ("u16be", self.chk_u16be))
               if chk.isChecked()]
        return tuple(out) or ("byte",)

    def _range_find(self) -> None:
        lo, hi = sorted((self.lo.value(), self.hi.value()))
        self._hits = find_in_range(self.store, lo, hi, fields=self._fields())
        self._show_hits()

    def _range_refine(self) -> None:
        lo, hi = sorted((self.lo.value(), self.hi.value()))
        self._hits = refine(self._hits, self.store, lo, hi)
        self._show_hits()

    def _show_hits(self) -> None:
        t = self.tbl_range
        t.setRowCount(0)
        shown = self._hits[:500]
        for h in shown:
            r = t.rowCount()
            t.insertRow(r)
            t.setItem(r, 0, _item(format_id(*h.key), mono=True, data=(h.key, h.byte_index)))
            t.setItem(r, 1, _item(f"B{h.byte_index} {FIELD_LABEL.get(h.field, h.field)}", mono=True))
            t.setItem(r, 2, _item(str(h.value), mono=True, right=True))
        more = f" (se muestran {len(shown)})" if len(self._hits) > len(shown) else ""
        self.lbl_hits.setText(f"{len(self._hits)} coincidencias{more}")
        self.btn_refine.setEnabled(bool(self._hits))

    # ============================================================ Correlación
    def _build_corr(self) -> QWidget:
        w = QWidget()
        help_ = QLabel(
            "Elige una curva de la gráfica (por ejemplo una señal ya conocida, como la velocidad) y busca los "
            "campos que se mueven igual o al revés. Útil para encontrar señales relacionadas."
        )
        help_.setObjectName("muted")
        help_.setWordWrap(True)
        self.ref_combo = QComboBox()
        self.ref_combo.setMinimumWidth(220)
        self.ref_combo.setPlaceholderText("Grafica antes una serie")
        btn_reload = QPushButton("Actualizar lista")
        btn_reload.clicked.connect(self.reload_series)
        self.min_r = QDoubleSpinBox()
        self.min_r.setRange(0.1, 1.0)
        self.min_r.setSingleStep(0.05)
        self.min_r.setValue(0.7)
        btn_corr = QPushButton("Buscar correlación")
        btn_corr.clicked.connect(self._correlate)
        row = QHBoxLayout()
        row.addWidget(QLabel("Referencia"))
        row.addWidget(self.ref_combo)
        row.addWidget(btn_reload)
        row.addSpacing(10)
        row.addWidget(QLabel("|r| mínimo"))
        row.addWidget(self.min_r)
        row.addStretch(1)
        row.addWidget(btn_corr)
        self.tbl_corr = _table(["ID", "Campo", "r"])
        self.tbl_corr.cellDoubleClicked.connect(lambda r, _c: self._activate(self.tbl_corr, r))
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.addWidget(help_)
        lay.addLayout(row)
        lay.addWidget(self.tbl_corr, 1)
        return w

    def reload_series(self) -> None:
        current = self.ref_combo.currentText()
        self.ref_combo.clear()
        series = self._series_provider() if self._series_provider else {}
        self.ref_combo.addItems(list(series))
        if current:
            idx = self.ref_combo.findText(current)
            if idx >= 0:
                self.ref_combo.setCurrentIndex(idx)

    def _correlate(self) -> None:
        series = self._series_provider() if self._series_provider else {}
        ref = series.get(self.ref_combo.currentText())
        t = self.tbl_corr
        t.setRowCount(0)
        if ref is None or len(ref[0]) < 10:
            t.insertRow(0)
            t.setItem(0, 0, _item("Grafica una serie con datos suficientes y elígela como referencia."))
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            results = correlate(self.store, ref[0], ref[1], min_abs=self.min_r.value())
        finally:
            self.unsetCursor()
        for c in results:
            r = t.rowCount()
            t.insertRow(r)
            t.setItem(r, 0, _item(format_id(*c.key), mono=True, data=(c.key, c.byte_index)))
            t.setItem(r, 1, _item(f"B{c.byte_index} {FIELD_LABEL.get(c.field, c.field)}", mono=True))
            item = _item(f"{c.r:+.3f}", mono=True, right=True)
            item.setForeground(_color(C.UP if c.r > 0 else C.DOWN))
            t.setItem(r, 2, item)

    # ============================================================ común
    def _activate(self, table: QTableWidget, row: int) -> None:
        item = table.item(row, 0)
        data = item.data(Qt.ItemDataRole.UserRole) if item else None
        if data:
            key, byte_index = data
            self.showField.emit(key, byte_index)

    def reset(self) -> None:
        """Al limpiar los datos, los intervalos A/B dejan de tener sentido."""
        for which in ("A", "B"):
            self._set_checked(which, False)
        self.btn_a.setEnabled(True)
        self.btn_b.setEnabled(True)
        self._capturing = None
        self._state_a = self._state_b = None
        self.lbl_a.setText("A: —")
        self.lbl_b.setText("B: —")
        self.btn_compare.setEnabled(False)
        self._hits = []
        self.btn_refine.setEnabled(False)


def _color(hex_color: str):
    from PySide6.QtGui import QBrush, QColor

    return QBrush(QColor(hex_color))

