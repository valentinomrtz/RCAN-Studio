"""Gráfica en tiempo real de bytes crudos y señales DBC (pyqtgraph)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.dbc import SignalDatabase
from ..core.frame import CanFrame, MessageKey, format_id
from ..core.store import MessageStore
from .theme import C

MAX_POINTS = 20000

SeriesId = tuple[str, MessageKey, object]  # ("byte", key, idx) | ("sig", key, name)


@dataclass
class Series:
    sid: SeriesId
    label: str
    color: str
    curve: pg.PlotDataItem
    xs: deque = field(default_factory=lambda: deque(maxlen=MAX_POINTS))
    ys: deque = field(default_factory=lambda: deque(maxlen=MAX_POINTS))
    np_x: np.ndarray = field(default_factory=lambda: np.empty(0))  # copia cacheada en redraw()
    np_y: np.ndarray = field(default_factory=lambda: np.empty(0))


class PlotPanel(QWidget):
    seriesChanged = Signal()

    WINDOWS = (("10 s", 10.0), ("30 s", 30.0), ("60 s", 60.0), ("5 min", 300.0), ("Todo", 0.0))

    def __init__(self, store: MessageStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.db: SignalDatabase | None = None
        self.series: dict[SeriesId, Series] = {}
        self._color_idx = 0
        self._markers: list[tuple[float, str]] = []  # (timestamp absoluto, etiqueta)
        self._marker_lines: list[pg.InfiniteLine] = []
        self._marker_t0: float | None = None

        pg.setConfigOptions(antialias=True)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        head = QFrame()
        head.setObjectName("panelHeader")
        bar = QHBoxLayout(head)
        bar.setContentsMargins(10, 3, 10, 3)
        bar.setSpacing(8)
        title = QLabel("Gráfica")
        title.setObjectName("sectionTitle")
        bar.addWidget(title)
        bar.addStretch(1)
        self.cursors = QCheckBox("Cursores Δ")
        self.cursors.setToolTip("Dos cursores de medida: Δt y Δvalor entre ellos (como en CANalyzer)")
        self.cursors.toggled.connect(self._toggle_cursors)
        self.normalize = QCheckBox("Normalizar")
        self.normalize.setToolTip("Escala cada serie a 0..1 para comparar formas (útil para correlacionar)")
        self.follow = QCheckBox("Seguir")
        self.follow.setChecked(True)
        self.window = QComboBox()
        for text, _ in self.WINDOWS:
            self.window.addItem(text)
        self.window.setCurrentIndex(1)
        clear = QPushButton("Quitar todo")
        clear.clicked.connect(self.clear_series)
        for w in (self.cursors, self.normalize, self.follow, QLabel("Ventana"), self.window, clear):
            bar.addWidget(w)
        root.addWidget(head)

        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.15)
        self.plot.setLabel("bottom", "tiempo", units="s")
        self.plot.setMenuEnabled(False)
        self.legend = self.plot.addLegend(offset=(10, 10))
        self.empty_hint = pg.TextItem("Clic en un byte del mapa de bits o marca una señal para graficarla", anchor=(0.5, 0.5))
        self.plot.addItem(self.empty_hint)
        self.empty_hint.setPos(0.5, 0.5)
        self.plot.setXRange(0, 1)
        self.plot.setYRange(0, 1)

        # Cursor de lectura (sigue al ratón) con los valores de cada serie.
        self.vline = pg.InfiniteLine(angle=90, movable=False)
        self.plot.addItem(self.vline, ignoreBounds=True)
        self.readout = pg.TextItem(anchor=(0, 1))
        self.plot.addItem(self.readout, ignoreBounds=True)
        self.vline.hide()
        self.readout.hide()
        self._mouse_proxy = pg.SignalProxy(self.plot.scene().sigMouseMoved, rateLimit=30, slot=self._on_mouse)

        # Cursores de medida.
        self.c1 = pg.InfiniteLine(angle=90, movable=True)
        self.c2 = pg.InfiniteLine(angle=90, movable=True)
        for c in (self.c1, self.c2):
            c.hide()
            c.sigPositionChanged.connect(self._update_measure)
            self.plot.addItem(c, ignoreBounds=True)
        root.addWidget(self.plot, 1)

        self.measure = QLabel("")
        self.measure.setObjectName("muted")
        foot = QFrame()
        foot.setObjectName("footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(10, 2, 10, 2)
        fl.addWidget(self.measure, 1)
        self.foot = foot
        foot.hide()
        root.addWidget(foot)
        self.apply_theme()

    def apply_theme(self) -> None:
        self.plot.setBackground(C.SURFACE)
        for name in ("bottom", "left"):
            ax = self.plot.getAxis(name)
            ax.setPen(pg.mkPen(C.BORDER))
            ax.setTextPen(pg.mkPen(C.MUTED))
        self.legend.setBrush(pg.mkBrush(C.SURFACE_2))
        self.legend.setPen(pg.mkPen(C.BORDER))
        self.legend.setLabelTextColor(C.TEXT)
        self.empty_hint.setColor(C.FAINT)
        self.vline.setPen(pg.mkPen(C.FAINT, style=Qt.PenStyle.DashLine))
        self.readout.setColor(C.TEXT)
        self.readout.fill = pg.mkBrush(C.SURFACE_2)
        for c, color in ((self.c1, C.ACCENT), (self.c2, C.WARN)):
            c.setPen(pg.mkPen(color, width=1))
            c.setHoverPen(pg.mkPen(color, width=2))
        for i, series in enumerate(self.series.values()):
            series.color = C.PLOT[i % len(C.PLOT)]
            series.curve.setPen(pg.mkPen(series.color, width=1.5))
        self.seriesChanged.emit()
        if getattr(self, "_markers", None):
            self._draw_markers()

    # Cursores -------------------------------------------------------------
    def _value_at(self, series: "Series", t_abs: float) -> float | None:
        if series.np_x.size == 0:
            return None
        idx = int(np.searchsorted(series.np_x, t_abs, side="right")) - 1
        if idx < 0:
            return None
        return float(series.np_y[idx])

    def _on_mouse(self, evt) -> None:
        pos = evt[0]
        if not self.series or not self.plot.sceneBoundingRect().contains(pos):
            self.vline.hide()
            self.readout.hide()
            return
        p = self.plot.getViewBox().mapSceneToView(pos)
        t0 = self.store.t0 or 0.0
        lines = [f"t = {p.x():.4f} s"]
        for s in self.series.values():
            v = self._value_at(s, p.x() + t0)
            if v is not None and v == v:
                lines.append(f"<span style='color:{s.color}'>{s.label}</span>: {v:.6g}")
        self.vline.setPos(p.x())
        self.readout.setHtml("<div style='padding:2px 4px'>" + "<br>".join(lines) + "</div>")
        self.readout.setPos(p.x(), p.y())
        self.vline.show()
        self.readout.show()

    def _toggle_cursors(self, on: bool) -> None:
        if on:
            (x0, x1), _ = self.plot.viewRange()
            span = x1 - x0
            self.c1.setPos(x0 + span * 0.35)
            self.c2.setPos(x0 + span * 0.65)
            self.follow.setChecked(False)  # los cursores son sobre datos quietos
        self.c1.setVisible(on)
        self.c2.setVisible(on)
        self.foot.setVisible(on)
        self._update_measure()

    def _update_measure(self) -> None:
        if not self.cursors.isChecked():
            return
        t0 = self.store.t0 or 0.0
        a, b = self.c1.value(), self.c2.value()
        parts = [f"t1 = {a:.4f} s", f"t2 = {b:.4f} s", f"Δt = {(b - a) * 1000:.2f} ms"]
        for s in self.series.values():
            va, vb = self._value_at(s, a + t0), self._value_at(s, b + t0)
            if va is not None and vb is not None and va == va and vb == vb:
                parts.append(f"{s.label}: Δ {vb - va:+.6g}")
        self.measure.setText("     ".join(parts))

    # API -----------------------------------------------------------------
    def set_database(self, db: SignalDatabase | None) -> None:
        if db is self.db:
            return
        self.db = db
        for sid in [s for s in self.series if s[0] == "sig"]:
            self.remove_series(sid)

    def toggle_byte(self, key: MessageKey, index: int) -> None:
        sid: SeriesId = ("byte", key, index)
        if sid in self.series:
            self.remove_series(sid)
        else:
            self.add_series(sid, f"{format_id(*key)} · B{index}")

    def set_signal(self, key: MessageKey, name: str, enabled: bool) -> None:
        sid: SeriesId = ("sig", key, name)
        if enabled and sid not in self.series:
            self.add_series(sid, f"{format_id(*key)} · {name}")
        elif not enabled and sid in self.series:
            self.remove_series(sid)

    def colors_for(self, key: MessageKey | None) -> tuple[dict[int, str], dict[str, str]]:
        bytes_c: dict[int, str] = {}
        sigs_c: dict[str, str] = {}
        for (kind, k, ref), s in self.series.items():
            if k != key:
                continue
            if kind == "byte":
                bytes_c[ref] = s.color
            else:
                sigs_c[ref] = s.color
        return bytes_c, sigs_c

    def add_series(self, sid: SeriesId, label: str) -> None:
        color = C.PLOT[self._color_idx % len(C.PLOT)]
        self._color_idx += 1
        curve = self.plot.plot([], [], pen=pg.mkPen(color, width=1.5), name=label)
        curve.setClipToView(True)
        curve.setDownsampling(auto=True, method="peak")
        series = Series(sid, label, color, curve)
        self.series[sid] = series
        stats = self.store.messages.get(sid[1])
        if stats is not None:  # rellenar con el histórico ya capturado
            for ts, data in stats.history:
                self._append(series, ts, data)
        self.empty_hint.setVisible(False)
        self.seriesChanged.emit()
        self.redraw()

    def remove_series(self, sid: SeriesId) -> None:
        series = self.series.pop(sid, None)
        if series is not None:
            self.plot.removeItem(series.curve)
            self.legend.removeItem(series.curve)
        self.empty_hint.setVisible(not self.series)
        self.seriesChanged.emit()

    def clear_series(self) -> None:
        for sid in list(self.series):
            self.remove_series(sid)

    def reset_data(self) -> None:
        for s in self.series.values():
            s.xs.clear()
            s.ys.clear()
        self.redraw()

    def feed(self, frames: list[CanFrame]) -> None:
        if not self.series:
            return
        by_key: dict[MessageKey, list[Series]] = {}
        for s in self.series.values():
            by_key.setdefault(s.sid[1], []).append(s)
        for f in frames:
            targets = by_key.get(f.key)
            if targets:
                for s in targets:
                    self._append(s, f.timestamp, f.data)

    def redraw(self) -> None:
        if not self.series:
            return
        t0 = self.store.t0 or 0.0
        latest = self.store.relative(self.store.latest_ts) if self.store.t0 is not None else 0.0
        for s in self.series.values():
            if not s.xs:
                s.curve.setData([], [])
                continue
            s.np_x = np.fromiter(s.xs, dtype=float, count=len(s.xs))
            s.np_y = np.fromiter(s.ys, dtype=float, count=len(s.ys))
            x = s.np_x - t0
            y = s.np_y
            if self.normalize.isChecked():
                lo, hi = np.nanmin(y), np.nanmax(y)
                y = (y - lo) / (hi - lo) if hi > lo else y * 0
            s.curve.setData(x, y, connect="finite")
        if self.follow.isChecked():
            window = self.WINDOWS[self.window.currentIndex()][1]
            self.plot.enableAutoRange(axis="y")
            if window > 0:
                self.plot.setXRange(max(0.0, latest - window), max(window, latest), padding=0.01)
            else:
                self.plot.enableAutoRange(axis="x")
        self._update_measure()
        if self._markers and self._marker_t0 != self.store.t0:
            self._draw_markers()

    # Marcadores de evento ---------------------------------------------------
    def set_markers(self, markers: list[tuple[float, str]]) -> None:
        """Líneas verticales etiquetadas en los instantes marcados por el usuario («aquí pisé el freno»)."""
        self._markers = list(markers)
        self._draw_markers()

    def _draw_markers(self) -> None:
        for line in self._marker_lines:
            self.plot.removeItem(line)
        self._marker_lines = []
        self._marker_t0 = self.store.t0
        t0 = self.store.t0 or 0.0
        pen = pg.mkPen(C.WARN, width=1, style=Qt.PenStyle.DashLine)
        for ts, label in self._markers:
            line = pg.InfiniteLine(
                pos=ts - t0, angle=90, movable=False, pen=pen, label=label,
                labelOpts={"position": 0.96, "color": C.WARN, "fill": pg.mkBrush(C.SURFACE_2), "movable": False},
            )
            self.plot.addItem(line, ignoreBounds=True)
            self._marker_lines.append(line)

    # Interno -------------------------------------------------------------
    def _append(self, series: Series, ts: float, data: bytes) -> None:
        kind, key, ref = series.sid
        if kind == "byte":
            value = float(data[ref]) if ref < len(data) else float("nan")
        else:
            if self.db is None:
                return
            value = self.db.decode_numeric(key, data).get(ref, float("nan"))
            if value != value and self.db.is_multiplexed(key):
                return  # la trama lleva otra señal: no es un hueco
        series.xs.append(ts)
        series.ys.append(value)
