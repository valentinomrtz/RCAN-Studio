"""Modelos Qt para la vista por ID (estilo PCAN-View / SavvyCAN) y la traza cronológica."""

from __future__ import annotations

import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView

from ..core.dbc import SignalDatabase
from ..core.frame import CanFrame, MessageKey, format_data, format_id
from ..core.j1939 import name_for as j1939_name
from ..core.store import MessageStats, MessageStore
from .theme import C, mono_font

STATS_ROLE = Qt.ItemDataRole.UserRole + 1
SORT_ROLE = Qt.ItemDataRole.UserRole + 2
FRAME_ROLE = Qt.ItemDataRole.UserRole + 3
FADE_SECONDS = 1.5

ALIGN_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


class MessageTableModel(QAbstractTableModel):
    COLS = ("ID", "Mensaje / nota", "Len", "Datos", "Ciclo (ms)", "Mín (ms)", "Máx (ms)", "Jitter (ms)", "Frec. (Hz)", "Recuento")
    COL_ID, COL_NAME, COL_DLC, COL_DATA, COL_PERIOD, COL_TMIN, COL_TMAX, COL_JITTER, COL_FREQ, COL_COUNT = range(10)

    def __init__(self, store: MessageStore):
        super().__init__()
        self.store = store
        self.db: SignalDatabase | None = None
        self._keys: list[MessageKey] = []
        self._mono = mono_font(9)
        self._mono_bold = mono_font(9)
        self._mono_bold.setBold(True)

    # API -----------------------------------------------------------------
    def set_database(self, db: SignalDatabase | None) -> None:
        self.db = db
        self.refresh()

    def add_keys(self, keys: list[MessageKey]) -> None:
        if not keys:
            return
        start = len(self._keys)
        self.beginInsertRows(QModelIndex(), start, start + len(keys) - 1)
        self._keys.extend(keys)
        self.endInsertRows()

    def reset(self) -> None:
        self.beginResetModel()
        self._keys = list(self.store.messages.keys())
        self.endResetModel()

    def refresh(self) -> None:
        if self._keys:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._keys) - 1, len(self.COLS) - 1))

    def key_at(self, row: int) -> MessageKey | None:
        return self._keys[row] if 0 <= row < len(self._keys) else None

    def row_of(self, key: MessageKey) -> int:
        try:
            return self._keys.index(key)
        except ValueError:
            return -1

    notes: dict[MessageKey, str] = {}  # la ventana principal sustituye este dict compartido

    def name_of(self, key: MessageKey) -> str:
        """Nombre del DBC y, si la hay, la nota del usuario («ENGINE_DATA · ¿rpm?»)."""
        name = (self.db.message_name(key) if self.db else "") or j1939_name(key)
        note = self.notes.get(key, "")
        return f"{name} · {note}" if name and note else (name or note)

    # Qt ------------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._keys)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        key = self._keys[index.row()]
        stats = self.store.messages.get(key)
        if stats is None:
            return None
        col = index.column()
        if role == STATS_ROLE:
            return stats
        if role == Qt.ItemDataRole.DisplayRole:
            if col == self.COL_ID:
                return format_id(*key)
            if col == self.COL_NAME:
                return self.name_of(key)
            if col == self.COL_DLC:
                return stats.dlc
            if col == self.COL_DATA:
                return format_data(stats.data)
            if col == self.COL_PERIOD:
                return f"{stats.period * 1000:.1f}" if stats.period else "—"
            if col == self.COL_TMIN:
                return f"{stats.cycle_min * 1000:.1f}" if stats.cycle_min else "—"
            if col == self.COL_TMAX:
                return f"{stats.cycle_max * 1000:.1f}" if stats.cycle_max else "—"
            if col == self.COL_JITTER:
                return f"{stats.jitter * 1000:.2f}" if stats.jitter else "—"
            if col == self.COL_FREQ:
                return f"{stats.frequency:.1f}" if stats.period else "—"
            if col == self.COL_COUNT:
                return f"{stats.count:,}".replace(",", ".")
        if role == SORT_ROLE:
            return (
                stats.arbitration_id + (1 << 32 if stats.is_extended else 0),
                self.name_of(key),
                stats.dlc,
                stats.data,
                stats.period,
                stats.cycle_min,
                stats.cycle_max,
                stats.jitter,
                stats.frequency,
                stats.count,
            )[col]
        def ref_hit() -> bool:
            return self.store.has_reference and (stats.new_since_ref or bool(stats.bytes_changed_since_ref()))

        if role == Qt.ItemDataRole.FontRole:
            if col == self.COL_ID:
                return self._mono_bold if ref_hit() else self._mono
            if col == self.COL_DATA:
                return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole:
            right = (self.COL_DLC, self.COL_PERIOD, self.COL_TMIN, self.COL_TMAX, self.COL_JITTER, self.COL_FREQ,
                     self.COL_COUNT)
            return ALIGN_RIGHT if col in right else ALIGN_LEFT
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == self.COL_ID:
                if ref_hit():
                    return QColor(C.ACCENT)
                return QColor(C.EXT if stats.is_extended else C.TEXT)
            if col == self.COL_NAME:
                return QColor(C.TEXT)
            if col in (self.COL_PERIOD, self.COL_TMIN, self.COL_TMAX, self.COL_JITTER, self.COL_FREQ, self.COL_COUNT,
                       self.COL_DLC):
                return QColor(C.MUTED)
        if role == Qt.ItemDataRole.ToolTipRole and col == self.COL_ID:
            kind = "Extendido (29 bit)" if stats.is_extended else "Estándar (11 bit)"
            extra = ""
            if stats.new_since_ref:
                extra = "<br><b>Apareció después de la referencia</b>"
            elif ref_hit():
                extra = "<br><b>Bytes con cambios nuevos: " + ", ".join(f"B{b}" for b in stats.bytes_changed_since_ref()) + "</b>"
            return f"0x{stats.arbitration_id:X} · {kind}{' · CAN FD' if stats.is_fd else ''}{extra}"
        return None


class ByteDelegate(QStyledItemDelegate):
    """Pinta los bytes resaltando los que han cambiado recientemente (azul sube, naranja baja)."""

    def __init__(self, store: MessageStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.font = mono_font(9)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        stats = index.data(STATS_ROLE)
        frame = index.data(FRAME_ROLE)
        if stats is None and frame is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setFont(self.font)
        fm = painter.fontMetrics()
        cell_w = fm.horizontalAdvance("00") + 6
        x = option.rect.x() + 4
        y = option.rect.y() + 2
        h = option.rect.height() - 4
        now = self.store.latest_ts
        data = stats.data if stats is not None else frame.data
        for i, b in enumerate(data):
            rect = QRect(x, y, cell_w, h)
            if stats is not None:
                age = now - stats.byte_change_ts[i]
                if age < FADE_SECONDS:
                    fresh = 1 - age / FADE_SECONDS
                    color = QColor(C.UP if stats.byte_change_dir[i] > 0 else C.DOWN)
                    bg = QColor(color)
                    bg.setAlphaF(0.28 * fresh + 0.04)
                    painter.fillRect(rect, bg)
                    text = QColor(C.TEXT)
                    text.setRed(int(text.red() + (color.red() - text.red()) * fresh))
                    text.setGreen(int(text.green() + (color.green() - text.green()) * fresh))
                    text.setBlue(int(text.blue() + (color.blue() - text.blue()) * fresh))
                    painter.setPen(text)
                else:
                    painter.setPen(QColor(C.TEXT if b else C.FAINT))
            else:
                painter.setPen(QColor(C.TEXT if b else C.FAINT))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{b:02X}")
            x += cell_w + 1
            if x > option.rect.right():
                break
        painter.restore()


class TraceTableModel(QAbstractTableModel):
    COLS = ("Tiempo", "Δt (ms)", "Dir", "Canal", "ID", "Tipo", "Len", "Datos", "Mensaje")
    TIME_FORMATS = ("Desde inicio (s)", "Absoluto", "Desde referencia (s)", "Desde la anterior (ms)")
    COL_TIME, COL_DT, COL_DIR, COL_CH, COL_ID, COL_TYPE, COL_DLC, COL_DATA, COL_NAME = range(9)

    def __init__(self, store: MessageStore, max_rows: int = 20000):
        super().__init__()
        self.store = store
        self.db: SignalDatabase | None = None
        self.max_rows = max_rows
        self._rows: list[tuple[CanFrame, float]] = []
        self._last_ts: dict[MessageKey, float] = {}
        self._mono = mono_font(9)
        self.time_format = 0
        self.time_ref: float | None = None  # referencia de tiempo estilo Wireshark (*REF*)

    def set_database(self, db: SignalDatabase | None) -> None:
        self.db = db
        self.refresh_names()

    def refresh_names(self) -> None:
        if self._rows:
            self.dataChanged.emit(self.index(0, self.COL_NAME), self.index(len(self._rows) - 1, self.COL_NAME))

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self._last_ts.clear()
        self.endResetModel()

    def frames(self) -> list[CanFrame]:
        return [f for f, _ in self._rows]

    def append(self, frames: list[CanFrame]) -> None:
        if not frames:
            return
        frames = frames[-self.max_rows :]
        new_rows = []
        for f in frames:
            prev = self._last_ts.get(f.key)
            self._last_ts[f.key] = f.timestamp
            new_rows.append((f, (f.timestamp - prev) * 1000 if prev is not None else float("nan")))
        overflow = len(self._rows) + len(new_rows) - self.max_rows
        if overflow > 0:
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()
        start = len(self._rows)
        self.beginInsertRows(QModelIndex(), start, start + len(new_rows) - 1)
        self._rows.extend(new_rows)
        self.endInsertRows()

    def set_time_format(self, fmt: int) -> None:
        self.time_format = 0 if (fmt == 2 and self.time_ref is None) else fmt
        self._emit_time_changed()

    def set_time_reference(self, ts: float | None) -> None:
        self.time_ref = ts
        if ts is not None:
            self.time_format = 2
        elif self.time_format == 2:
            self.time_format = 0
        self._emit_time_changed()

    def _emit_time_changed(self) -> None:
        if self._rows:
            self.dataChanged.emit(self.index(0, self.COL_TIME), self.index(len(self._rows) - 1, self.COL_TIME))
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, self.COL_TIME, self.COL_TIME)

    def _format_time(self, row: int, frame: CanFrame) -> str:
        ts = frame.timestamp
        if self.time_format == 1:
            if ts > 1e9:  # epoch: hora local con microsegundos
                import datetime as _dt

                return _dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")
            return f"{ts:.6f}"
        if self.time_format == 2 and self.time_ref is not None:
            if ts == self.time_ref:
                return "*REF*"
            return f"{ts - self.time_ref:+.6f}"
        if self.time_format == 3:
            prev = self._rows[row - 1][0].timestamp if row > 0 else ts
            return f"{(ts - prev) * 1000:.3f}"
        return f"{self.store.relative(ts):.6f}"

    def frame_at(self, row: int) -> CanFrame | None:
        return self._rows[row][0] if 0 <= row < len(self._rows) else None

    notes: dict[MessageKey, str] = {}  # la ventana principal sustituye este dict compartido

    def name_of(self, key: MessageKey) -> str:
        """Nombre del DBC y, si la hay, la nota del usuario («ENGINE_DATA · ¿rpm?»)."""
        name = (self.db.message_name(key) if self.db else "") or j1939_name(key)
        note = self.notes.get(key, "")
        return f"{name} · {note}" if name and note else (name or note)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if section == self.COL_TIME:
                return ("Tiempo (s)", "Tiempo abs.", "Tiempo ref. (s)", "Δ anterior (ms)")[self.time_format]
            return self.COLS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        frame, dt = self._rows[index.row()]
        col = index.column()
        if role == FRAME_ROLE:
            return frame
        if role == Qt.ItemDataRole.DisplayRole:
            if col == self.COL_TIME:
                return self._format_time(index.row(), frame)
            if col == self.COL_DT:
                return "" if math.isnan(dt) else f"{dt:.1f}"
            if col == self.COL_DIR:
                return "Rx" if frame.is_rx else "Tx"
            if col == self.COL_CH:
                return frame.channel
            if col == self.COL_ID:
                return format_id(frame.arbitration_id, frame.is_extended)
            if col == self.COL_TYPE:
                return ("EXT" if frame.is_extended else "STD") + (" FD" if frame.is_fd else "")
            if col == self.COL_DLC:
                return frame.dlc
            if col == self.COL_DATA:
                return format_data(frame.data)
            if col == self.COL_NAME:
                return self.name_of(frame.key)
        if role == Qt.ItemDataRole.FontRole and col in (self.COL_TIME, self.COL_DT, self.COL_ID, self.COL_DATA):
            return self._mono
        if role == Qt.ItemDataRole.ForegroundRole:
            if not frame.is_rx:
                return QColor(C.WARN)  # Tx en otro tono, como en PCAN-View / CANalyzer
            if col == self.COL_TIME and self.time_ref is not None and frame.timestamp == self.time_ref:
                return QColor(C.ACCENT)
            if col == self.COL_ID:
                return QColor(C.EXT if frame.is_extended else C.TEXT)
            if col in (self.COL_TIME, self.COL_DT, self.COL_CH, self.COL_TYPE, self.COL_DLC):
                return QColor(C.MUTED)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (self.COL_TIME, self.COL_DT, self.COL_DLC):
            return ALIGN_RIGHT
        return None


class IdFilterProxy(QSortFilterProxyModel):
    """Filtro por texto: 'c4, 1a0' incluye; '-25' excluye; coincide con ID hex o nombre del DBC."""

    def __init__(self, id_column: int, name_column: int, parent=None):
        super().__init__(parent)
        self.id_column = id_column
        self.name_column = name_column
        self._include: list[str] = []
        self._exclude: list[str] = []
        self.ref_only = False  # solo IDs con cambios desde la referencia (Sniffer)
        self.setSortRole(SORT_ROLE)

    def set_ref_only(self, enabled: bool) -> None:
        self.ref_only = enabled
        self.invalidateFilter()

    def set_filter_text(self, text: str) -> None:
        tokens = [t.strip().lower().removeprefix("0x") for t in text.replace(";", ",").split(",")]
        tokens = [t for t in tokens if t]
        self._exclude = [t[1:].removeprefix("0x") for t in tokens if t.startswith("-") and len(t) > 1]
        self._include = [t for t in tokens if not t.startswith("-")]
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if self.ref_only:
            stats = model.data(model.index(source_row, self.id_column, source_parent), STATS_ROLE)
            if stats is not None and not (stats.new_since_ref or stats.bytes_changed_since_ref()):
                return False
        if not self._include and not self._exclude:
            return True
        ident = str(model.data(model.index(source_row, self.id_column, source_parent)) or "").lower()
        name = str(model.data(model.index(source_row, self.name_column, source_parent)) or "").lower()
        stripped = ident.lstrip("0") or "0"

        def match(tok: str) -> bool:
            return tok == stripped or tok == ident or tok in name

        if any(match(t) for t in self._exclude):
            return False
        return not self._include or any(match(t) for t in self._include)


def stats_of(index: QModelIndex) -> MessageStats | None:
    return index.data(STATS_ROLE) if index.isValid() else None


class PlaceholderTable(QTableView):
    """Tabla que muestra una línea de ayuda discreta cuando está vacía."""

    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.placeholder = placeholder

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        model = self.model()
        if self.placeholder and model is not None and model.rowCount() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(C.FAINT))
            painter.drawText(self.viewport().rect().adjusted(0, 0, 0, -40), Qt.AlignmentFlag.AlignCenter, self.placeholder)
            painter.end()
