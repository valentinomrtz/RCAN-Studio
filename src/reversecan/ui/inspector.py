"""Inspector del ID seleccionado.

- Mapa de bits por frecuencia de cambio (Cabana) con rol detectado por byte.
- Referencia / notch (Sniffer de SavvyCAN): bits ruidosos atenuados y bits nuevos marcados.
- Señales del DBC superpuestas y creación de señales arrastrando bits (Cabana).
- Inspector de datos: el byte seleccionado interpretado como u8/i16/u32/float… (editores hex).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.analysis import ByteRole, classify_bytes, inspect_value
from ..core.dbc import SignalDatabase
from ..core.frame import MessageKey, format_id
from ..core.store import MessageStats, MessageStore
from .models import FADE_SECONDS
from .theme import C, heat_color, mono_font


def flip_heat(ratio: float) -> float:
    """Escala logarítmica: distingue bits que cambian a veces de los que nunca cambian."""
    if ratio <= 0:
        return 0.0
    return 0.12 + 0.88 * math.log10(1 + 99 * ratio) / 2


class BitGrid(QWidget):
    """Una fila por byte: 8 celdas de bit (7→0), valores, estadísticas y rol detectado."""

    byteToggled = Signal(int)  # clic simple: graficar el byte
    byteSelected = Signal(int)  # fila activa (para el inspector de datos)
    bitsDragged = Signal(tuple, tuple)  # (byte, bit) inicial y final de un arrastre

    CELL_W, CELL_H, LABEL_W, GAP, HEAD = 23, 20, 30, 1, 18
    EXTRA_COLS = (("hex", 30), ("dec", 34), ("cambios", 54), ("únicos", 46), ("rol", 52))

    def __init__(self, store: MessageStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.stats: MessageStats | None = None
        self.roles: list[ByteRole] = []
        self.layout_signals: list[tuple[str, list[tuple[int, int]]]] = []
        self.signal_colors: dict[str, str] = {}
        self.selected: dict[int, str] = {}  # byte -> color de su serie en la gráfica
        self.current_byte = 0
        self._drag_from: tuple[int, int] | None = None
        self._drag_to: tuple[int, int] | None = None
        self.font_mono = mono_font(9)
        self.font_small = mono_font(8)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    # ---------------------------------------------------------------- datos
    def set_stats(self, stats: MessageStats | None) -> None:
        self.stats = stats
        self.updateGeometry()
        self.update()

    def set_roles(self, roles: list[ByteRole]) -> None:
        self.roles = roles

    def set_layout(self, layout: list[tuple[str, list[tuple[int, int]]]], colors: dict[str, str]) -> None:
        self.layout_signals = layout
        self.signal_colors = colors
        self.update()

    def _rows(self) -> int:
        return max(1, self.stats.dlc) if self.stats else 8

    def sizeHint(self) -> QSize:  # noqa: N802
        width = self.LABEL_W + 8 * (self.CELL_W + self.GAP) + 10 + sum(w for _, w in self.EXTRA_COLS) + 8
        return QSize(width, self.HEAD + self._rows() * (self.CELL_H + self.GAP) + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    # ---------------------------------------------------------- geometría
    def _row_at(self, pos: QPoint) -> int:
        if pos.y() < self.HEAD or self.stats is None:
            return -1
        row = (pos.y() - self.HEAD) // (self.CELL_H + self.GAP)
        return row if row < self.stats.dlc else -1

    def _bit_at(self, pos: QPoint) -> int:
        x = pos.x() - self.LABEL_W
        if x < 0:
            return -1
        col = x // (self.CELL_W + self.GAP)
        return 7 - col if 0 <= col < 8 else -1

    def _drag_cells(self) -> set[tuple[int, int]]:
        if not (self._drag_from and self._drag_to):
            return set()
        a, b = self._drag_from, self._drag_to
        ra, rb = a[0] * 8 + (7 - a[1]), b[0] * 8 + (7 - b[1])
        lo, hi = min(ra, rb), max(ra, rb)
        return {(r // 8, 7 - r % 8) for r in range(lo, hi + 1)}

    # -------------------------------------------------------------- ratón
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        row, bit = self._row_at(pos), self._bit_at(pos)
        if row < 0:
            return
        self.current_byte = row
        self.byteSelected.emit(row)
        if bit >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self._drag_from = self._drag_to = (row, bit)
        else:
            self.byteToggled.emit(row)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        row, bit = self._row_at(pos), self._bit_at(pos)
        if self._drag_from is not None:
            if row >= 0 and bit >= 0:
                self._drag_to = (row, bit)
                self.update()
            return
        self._show_tooltip(event, row, bit)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_from is None:
            return
        a, b = self._drag_from, self._drag_to or self._drag_from
        self._drag_from = self._drag_to = None
        self.update()
        if a == b:
            self.byteToggled.emit(a[0])
        else:
            self.bitsDragged.emit(a, b)

    def _show_tooltip(self, event: QMouseEvent, row: int, bit: int) -> None:
        if self.stats is None or row < 0:
            QToolTip.hideText()
            return
        s = self.stats
        if bit >= 0:
            ratio = s.bit_flip_ratio(row, bit)
            owners = [n for n, cells in self.layout_signals if (row, bit) in cells]
            lines = [
                f"<b>Byte {row}, bit {bit}</b>  (bit {row * 8 + bit} Intel)",
                f"Cambia en el {ratio * 100:.2f} % de las tramas ({s.bit_flips[row * 8 + bit]})",
            ]
            if s.ref_flips is not None:
                if s.ref_flips[row * 8 + bit]:
                    lines.append("Ignorado: ya cambiaba durante la referencia")
                elif s.changed_since_ref(row, bit):
                    lines.append("<b>Ha cambiado desde la referencia</b>")
            if owners:
                lines.append("Señal: " + ", ".join(owners))
            lines.append(f"<span style='color:{C.MUTED}'>Clic: graficar byte · arrastrar: crear señal</span>")
        else:
            role = self.roles[row] if row < len(self.roles) else ByteRole("")
            lines = [f"<b>Byte {row}</b> = 0x{s.data[row]:02X} ({s.data[row]})"]
            if role.kind:
                lines.append(f"Rol probable: {role.tag} · {role.detail}")
            lines.append(f"<span style='color:{C.MUTED}'>Clic: añadir o quitar de la gráfica</span>")
        QToolTip.showText(event.globalPosition().toPoint(), "<br>".join(lines), self)

    # ------------------------------------------------------------- pintar
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setFont(self.font_small)
        p.setPen(QColor(C.FAINT))
        x = self.LABEL_W
        for bit in range(7, -1, -1):
            p.drawText(QRect(x, 0, self.CELL_W, self.HEAD - 2), Qt.AlignmentFlag.AlignCenter, str(bit))
            x += self.CELL_W + self.GAP
        x += 10
        for title, width in self.EXTRA_COLS:
            if title == "rol":
                p.drawText(QRect(x + 10, 0, width, self.HEAD - 2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
            else:
                p.drawText(QRect(x, 0, width, self.HEAD - 2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, title)
            x += width

        s = self.stats
        if s is None:
            p.setPen(QColor(C.MUTED))
            p.setFont(self.font())
            p.drawText(self.rect().adjusted(0, self.HEAD, 0, 0), Qt.AlignmentFlag.AlignCenter, "Ningún mensaje seleccionado")
            p.end()
            return

        now = self.store.latest_ts
        drag = self._drag_cells()
        has_ref = s.ref_flips is not None
        sig_of: dict[tuple[int, int], str] = {}
        for name, cells in self.layout_signals:
            for cell in cells:
                sig_of.setdefault(cell, name)

        for row in range(s.dlc):
            y = self.HEAD + row * (self.CELL_H + self.GAP)
            value = s.data[row]
            if row == self.current_byte:
                p.fillRect(QRect(0, y, self.LABEL_W - 4, self.CELL_H), QColor(C.ACCENT_SOFT))
            if row in self.selected:
                p.fillRect(QRect(0, y + 3, 3, self.CELL_H - 6), QColor(self.selected[row]))
            age = now - s.byte_change_ts[row]
            p.setFont(self.font_mono)
            p.setPen(QColor(C.TEXT if age < FADE_SECONDS else C.MUTED))
            p.drawText(QRect(0, y, self.LABEL_W - 8, self.CELL_H), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"B{row}")

            x = self.LABEL_W
            for bit in range(7, -1, -1):
                rect = QRect(x, y, self.CELL_W, self.CELL_H)
                flat = row * 8 + bit
                noisy = has_ref and s.ref_flips[flat] > 0
                if noisy:
                    p.fillRect(rect, QColor(C.SURFACE_2))
                    p.setPen(QPen(QColor(C.BORDER), 1))
                    p.drawLine(rect.bottomLeft(), rect.topRight())
                else:
                    p.fillRect(rect, heat_color(flip_heat(s.bit_flip_ratio(row, bit))))
                if has_ref and s.changed_since_ref(row, bit):
                    p.setPen(QPen(QColor(C.ACCENT), 2))
                    p.drawRect(rect.adjusted(1, 1, -1, -1))
                owner = sig_of.get((row, bit))
                if owner:
                    p.fillRect(QRect(rect.left(), rect.bottom() - 2, rect.width(), 3), QColor(self.signal_colors.get(owner, C.MUTED)))
                if (row, bit) in drag:
                    sel = QColor(C.ACCENT)
                    sel.setAlpha(110)
                    p.fillRect(rect, sel)
                on = (value >> bit) & 1
                p.setPen(QColor(C.ON if on else C.FAINT))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "1" if on else "0")
                x += self.CELL_W + self.GAP

            x += 10
            uniq = len(s.byte_values[row])
            role = self.roles[row] if row < len(self.roles) else ByteRole("")
            cols = (
                f"{value:02X}",
                str(value),
                str(s.byte_change_count[row]),
                f"{uniq}+" if uniq > 256 else str(uniq),
                role.tag,
            )
            for i, ((_, width), text) in enumerate(zip(self.EXTRA_COLS, cols)):
                if i == 0 and age < FADE_SECONDS:
                    p.setPen(QColor(C.UP if s.byte_change_dir[row] > 0 else C.DOWN))
                elif i == 0:
                    p.setPen(QColor(C.TEXT))
                elif i == 4:
                    p.setPen(QColor(C.TEXT if role.kind in ("counter", "checksum") else C.MUTED))
                else:
                    p.setPen(QColor(C.MUTED))
                if i == 4:
                    p.drawText(QRect(x + 10, y, width, self.CELL_H), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                else:
                    p.drawText(QRect(x, y, width, self.CELL_H), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
                x += width
        p.end()


class DataInspector(QTableWidget):
    """Valor de los bytes desde la fila activa interpretado en los tipos habituales."""

    def __init__(self, parent=None):
        super().__init__(0, 2, parent)
        self.setHorizontalHeaderLabels(["Tipo", "Valor"])
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(19)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hh = self.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.setFixedWidth(190)
        self._mono = mono_font(9)

    def show_values(self, data: bytes, offset: int) -> None:
        rows = inspect_value(data, offset) if data else []
        if self.rowCount() != len(rows):
            self.setRowCount(len(rows))
        for r, (name, value) in enumerate(rows):
            for c, text in enumerate((name, value)):
                item = self.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    if c == 1:
                        item.setFont(self._mono)
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    else:
                        item.setForeground(QColor(C.MUTED))
                    self.setItem(r, c, item)
                if item.text() != text:
                    item.setText(text)


class Inspector(QWidget):
    notes: dict = {}  # notas del usuario por ID (las fija la ventana principal)

    byteToggled = Signal(int)
    signalToggled = Signal(str, bool)
    createSignal = Signal(tuple, tuple)  # celdas inicial y final arrastradas

    def __init__(self, store: MessageStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.db: SignalDatabase | None = None
        self.key: MessageKey | None = None
        self.plotted_signals: dict[str, str] = {}
        self._roles_at = -1.0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        head = QFrame()
        head.setObjectName("panelHeader")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 4, 10, 4)
        hl.setSpacing(10)
        self.lbl_id = QLabel("—")
        self.lbl_id.setObjectName("h1")
        self.lbl_id.setFont(mono_font(12))
        self.lbl_name = QLabel("")
        self.lbl_meta = QLabel("")
        self.lbl_meta.setObjectName("meta")
        hl.addWidget(self.lbl_id)
        hl.addWidget(self.lbl_name)
        hl.addStretch(1)
        hl.addWidget(self.lbl_meta)
        root.addWidget(head)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.setSpacing(5)

        top = QHBoxLayout()
        top.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(4)
        title = QLabel("Frecuencia de cambio por bit")
        title.setObjectName("sectionTitle")
        left.addWidget(title)
        self.grid = BitGrid(store)
        self.grid.byteToggled.connect(self.byteToggled)
        self.grid.byteSelected.connect(lambda _b: self._update_inspector())
        self.grid.bitsDragged.connect(self.createSignal)
        scroll = QScrollArea()
        scroll.setWidget(self.grid)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumHeight(BitGrid.HEAD + 8 * (BitGrid.CELL_H + BitGrid.GAP) + 6)
        left.addWidget(scroll, 1)
        top.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(4)
        self.insp_title = QLabel("Inspector")
        self.insp_title.setObjectName("sectionTitle")
        right.addWidget(self.insp_title)
        self.data_inspector = DataInspector()
        right.addWidget(self.data_inspector, 1)
        top.addLayout(right)
        bl.addLayout(top, 3)
        bl.addWidget(self._legend())

        sig_title = QLabel("Señales (DBC)")
        sig_title.setObjectName("sectionTitle")
        bl.addWidget(sig_title)
        self.signals = QTableWidget(0, 5)
        self.signals.setHorizontalHeaderLabels(["", "Señal", "Valor", "Unidad", "Bits"])
        self.signals.verticalHeader().setVisible(False)
        self.signals.verticalHeader().setDefaultSectionSize(20)
        self.signals.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.signals.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.signals.setAlternatingRowColors(True)
        self.signals.setShowGrid(False)
        self.signals.setFrameShape(QFrame.Shape.NoFrame)
        hh = self.signals.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        modes = (QHeaderView.ResizeMode.ResizeToContents, QHeaderView.ResizeMode.Stretch) + (QHeaderView.ResizeMode.ResizeToContents,) * 3
        for col, mode in enumerate(modes):
            hh.setSectionResizeMode(col, mode)
        self.signals.itemChanged.connect(self._on_signal_item)
        bl.addWidget(self.signals, 2)
        self.sig_placeholder = QLabel("")
        self.sig_placeholder.setObjectName("muted")
        self.sig_placeholder.setWordWrap(True)
        bl.addWidget(self.sig_placeholder)
        root.addWidget(body, 1)
        self._signal_rows: list[str] = []
        self._rebuild_signals()

    def _legend(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self._swatches: list[tuple[QLabel, float]] = []
        for text, value in (("nunca", 0.0), ("raro", 0.02), ("a veces", 0.2), ("frecuente", 0.6), ("siempre", 1.0)):
            sw = QLabel()
            sw.setFixedSize(9, 9)
            self._swatches.append((sw, value))
            lab = QLabel(text)
            lab.setObjectName("muted")
            lay.addWidget(sw)
            lay.addWidget(lab)
            lay.addSpacing(6)
        lay.addStretch(1)
        hint = QLabel("Clic: graficar byte · Arrastrar bits: crear señal · N: referencia")
        hint.setObjectName("muted")
        lay.addWidget(hint)
        self.restyle()
        return w

    def restyle(self) -> None:
        """Recolorea lo que se pinta con colores fijos (al cambiar de tema)."""
        if hasattr(self, "data_inspector"):
            self.data_inspector.setRowCount(0)  # se recrean con los colores del tema nuevo
        for sw, value in getattr(self, "_swatches", []):
            sw.setStyleSheet(f"background:{heat_color(flip_heat(value)).name()}; border: 1px solid {C.BORDER};")
        if hasattr(self, "signals"):
            self._rebuild_signals()
        self.grid.update()

    # API -----------------------------------------------------------------
    def set_database(self, db: SignalDatabase | None) -> None:
        self.db = db
        self._rebuild_signals()
        self.refresh()

    def set_key(self, key: MessageKey | None) -> None:
        if key == self.key:
            return
        self.key = key
        self.grid.current_byte = 0
        self._roles_at = -1.0
        self._rebuild_signals()
        self.refresh()

    def set_plotted(self, bytes_colors: dict[int, str], signals_colors: dict[str, str]) -> None:
        self.grid.selected = bytes_colors
        self.plotted_signals = signals_colors
        self.signals.blockSignals(True)
        for row, name in enumerate(self._signal_rows):
            item = self.signals.item(row, 0)
            if item:
                item.setCheckState(Qt.CheckState.Checked if name in signals_colors else Qt.CheckState.Unchecked)
                item.setData(Qt.ItemDataRole.DecorationRole, QColor(signals_colors[name]) if name in signals_colors else None)
        self.signals.blockSignals(False)
        self._sync_layout()

    def refresh(self) -> None:
        stats = self.store.messages.get(self.key) if self.key else None
        self.grid.set_stats(stats)
        if stats is None:
            self.lbl_id.setText("—")
            self.lbl_name.setText("")
            self.lbl_meta.setText("")
            self.data_inspector.show_values(b"", 0)
            return
        # Las heurísticas son más caras: se recalculan como mucho una vez por segundo de bus.
        if self._roles_at < 0 or stats.last_ts - self._roles_at > 1.0:
            self.grid.set_roles(classify_bytes(stats))
            self._roles_at = stats.last_ts
        self.lbl_id.setText(format_id(*self.key) + "h")
        name = self.db.message_name(self.key) if self.db else ""
        note = self.notes.get(self.key, "")
        name = f"{name} · {note}" if name and note else (name or note)
        self.lbl_name.setText(name)
        self.lbl_name.setVisible(bool(name))
        jitter = f"  jitter {stats.jitter * 1000:.2f} ms" if stats.jitter else ""
        parts = [
            ("EXT" if stats.is_extended else "STD") + (" FD" if stats.is_fd else ""),
            f"Len {stats.dlc}",
            f"Ciclo {stats.period * 1000:.1f} ms{jitter}" if stats.period else "Ciclo —",
            f"{stats.count:,} tramas".replace(",", "."),
        ]
        self.lbl_meta.setText("     ".join(parts))
        self._update_inspector()
        self._update_signal_values(stats)

    # Interno -------------------------------------------------------------
    def _update_inspector(self) -> None:
        stats = self.store.messages.get(self.key) if self.key else None
        if stats is None:
            return
        off = min(self.grid.current_byte, max(0, stats.dlc - 1))
        self.insp_title.setText(f"Inspector · desde B{off}")
        self.data_inspector.show_values(stats.data, off)

    def _sync_layout(self) -> None:
        layout = self.db.signal_layout(self.key) if (self.db and self.key) else []
        palette = list(C.PLOT)
        colors = {name: self.plotted_signals.get(name, palette[i % len(palette)]) for i, (name, _) in enumerate(layout)}
        self.grid.set_layout(layout, colors)

    def _rebuild_signals(self) -> None:
        self.signals.blockSignals(True)
        names = self.db.signal_names(self.key) if (self.db and self.key) else []
        layout = dict(self.db.signal_layout(self.key)) if (self.db and self.key) else {}
        self._signal_rows = names
        self.signals.setRowCount(len(names))
        mono = mono_font(9)
        for row, name in enumerate(names):
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Unchecked)
            chk.setToolTip("Graficar")
            self.signals.setItem(row, 0, chk)
            self.signals.setItem(row, 1, QTableWidgetItem(name))
            val = QTableWidgetItem("")
            val.setFont(mono)
            val.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.signals.setItem(row, 2, val)
            unit = QTableWidgetItem("")
            unit.setForeground(QColor(C.MUTED))
            self.signals.setItem(row, 3, unit)
            cells = layout.get(name, [])
            bits = QTableWidgetItem(f"{cells[0][0] * 8 + cells[0][1]}|{len(cells)}" if cells else "")
            bits.setForeground(QColor(C.MUTED))
            bits.setFont(mono)
            bits.setToolTip("bit de inicio | longitud (convención DBC)")
            self.signals.setItem(row, 4, bits)
        self.signals.blockSignals(False)
        self.signals.setVisible(bool(names))
        self.sig_placeholder.setVisible(not names)
        if self.db is None:
            self.sig_placeholder.setText("Sin DBC. Arrastra sobre los bits para definir una señal, o carga un DBC (Ctrl+D).")
        else:
            self.sig_placeholder.setText(f"Sin señales para este ID en {self.db.name}. Arrastra sobre los bits para crear una.")
        self.set_plotted(self.grid.selected, self.plotted_signals)

    def _hold_multiplexed(self, stats: MessageStats) -> dict:
        """Último valor de cada señal multiplexada, leyendo solo las tramas nuevas desde el refresco anterior."""
        owner = (self.db, stats)  # los propios objetos: un id() se reutiliza al liberar el anterior
        if any(a is not b for a, b in zip(getattr(self, "_held_owner", (None, None)), owner)):
            self._held_owner, self._held, self._held_ts = owner, {}, float("-inf")
        fresh = []
        for ts, data in reversed(stats.history):
            if ts <= self._held_ts:
                break
            fresh.append((ts, data))
        for ts, data in reversed(fresh):
            self._held.update({d.name: d for d in self.db.decode(stats.key, data)})
            self._held_ts = ts
        return self._held

    def _update_signal_values(self, stats: MessageStats) -> None:
        if not self.db or not self._signal_rows:
            return
        decoded = {d.name: d for d in self.db.decode(stats.key, stats.data)}
        if self.db.is_multiplexed(stats.key):  # cada trama trae solo algunas señales: el resto, su último valor
            decoded = self._hold_multiplexed(stats)
        self.signals.blockSignals(True)
        for row, name in enumerate(self._signal_rows):
            d = decoded.get(name)
            text = "—"
            if d is not None:
                text = f"{d.value:.6g}" if isinstance(d.value, float) else str(d.value)
            self.signals.item(row, 2).setText(text)
            self.signals.item(row, 3).setText(d.unit if d else "")
            if d and d.comment:
                self.signals.item(row, 1).setToolTip(d.comment)
        self.signals.blockSignals(False)

    def _on_signal_item(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or item.row() >= len(self._signal_rows):
            return
        self.signalToggled.emit(self._signal_rows[item.row()], item.checkState() == Qt.CheckState.Checked)
