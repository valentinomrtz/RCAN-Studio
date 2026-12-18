"""Diálogo «Proponer DBC»: límites, orden de bytes, signo, contadores y checksums de cada ID, a partir del tráfico.

El cálculo está en :mod:`reversecan.core.autodbc` (CAN-D). Aquí solo se muestra la propuesta, con su
fiabilidad, y se pasa al DBC lo que el usuario marque.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.autodbc import ProposedSignal, propose, reliability, signal_name
from ..core.frame import MessageKey, format_id
from ..core.store import MessageStore
from .theme import C, mono_font

RECENT = 2000  # tramas recientes para contadores, checksums y signo
ID_COLUMNS = ("", "ID", "Mensaje", "Tramas", "Fiabilidad", "Propuesta")
SIG_COLUMNS = ("Nombre", "Tipo", "Bits (MSB → LSB)", "Longitud", "Orden", "Signo")
KIND_LABEL = {"signal": "señal", "counter": "contador", "checksum": "checksum"}
_ROLE_KEY = Qt.ItemDataRole.UserRole


@dataclass
class Proposal:
    key: MessageKey
    dlc: int
    frames: int
    reliability: str
    signals: list[ProposedSignal]

    def summary(self) -> str:
        kinds = [s.kind for s in self.signals]
        n = kinds.count("signal")
        parts = [f"{n} señal" if n == 1 else f"{n} señales"]
        parts += [KIND_LABEL[k] for k in ("counter", "checksum") if k in kinds]
        return " · ".join(parts)


def bit_label(p: int) -> str:
    """Posición MSB-first → «byte.bit» con bit 0 = LSB, como en el mapa de bits."""
    return f"{p // 8}.{7 - p % 8}"


def compute_proposals(store: MessageStore, progress=None) -> list[Proposal]:
    out = []
    items = list(store.messages.items())
    for n, (key, stats) in enumerate(items):
        if progress is not None and progress(n, len(items)):
            break
        bs = stats.bitstats
        if bs is None or bs.constant.all():
            continue
        recent = [d for _, d in list(stats.history)[-RECENT:] if 8 * len(d) == bs.width]
        payloads = np.frombuffer(b"".join(recent), dtype=np.uint8).reshape(len(recent), -1) if recent else None
        signals = propose(bs, payloads)
        if signals:
            out.append(Proposal(key, bs.width // 8, stats.count, reliability(bs), signals))
    return out


class AutoDbcDialog(QDialog):
    addRequested = Signal(object)  # list[Proposal]
    idActivated = Signal(int, bool)

    def __init__(self, store: MessageStore, db_lookup, parent: QWidget | None = None):
        """``db_lookup(key)`` devuelve el nombre del mensaje en el DBC y cuántas señales tiene."""
        super().__init__(parent)
        self.setWindowTitle("Proponer DBC")
        self.resize(1080, 600)
        self.store = store
        self.db_lookup = db_lookup
        self.proposals: list[Proposal] = []

        intro = QLabel(
            "Propone las señales de cada ID a partir de cómo cambian sus bits (método CAN-D): dónde empieza y "
            "acaba cada una, su orden de bytes y su signo, y qué campos son contadores o checksums. "
            "Cuanto más larga y variada sea la captura (conducir, no solo ralentí), mejor."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)

        self.only_new = QCheckBox("Solo IDs sin señales en el DBC")
        self.only_new.setChecked(True)
        self.only_new.toggled.connect(self._fill_ids)
        self.btn_refresh = QPushButton("Recalcular")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_add = QPushButton("Añadir marcados al DBC")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self._emit_add)
        self.status = QLabel("")
        self.status.setObjectName("muted")

        self.ids = self._table(ID_COLUMNS)
        self.ids.itemSelectionChanged.connect(self._fill_signals)
        self.ids.cellDoubleClicked.connect(self._on_double_click)
        self.signals = self._table(SIG_COLUMNS)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.ids)
        split.addWidget(self.signals)
        split.setSizes([520, 560])

        top = QHBoxLayout()
        top.addWidget(self.only_new)
        top.addStretch(1)
        top.addWidget(self.btn_refresh)
        top.addWidget(self.btn_add)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        layout.addWidget(self.status)

    @staticmethod
    def _table(columns: tuple[str, ...]) -> QTableWidget:
        t = QTableWidget(0, len(columns))
        t.setHorizontalHeaderLabels(columns)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        t.verticalHeader().setVisible(False)
        t.setAlternatingRowColors(True)
        header = t.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(columns) - 1, QHeaderView.ResizeMode.Stretch)
        return t

    # ------------------------------------------------------------- cálculo
    def refresh(self) -> None:
        total = len(self.store.messages)
        dlg = QProgressDialog("Analizando IDs…", "Cancelar", 0, max(1, total), self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(400)

        def progress(n: int, _total: int) -> bool:
            dlg.setValue(n)
            QApplication.processEvents()
            return dlg.wasCanceled()

        self.proposals = compute_proposals(self.store, progress)
        dlg.setValue(max(1, total))
        self._fill_ids()

    def _visible(self) -> list[Proposal]:
        if not self.only_new.isChecked():
            return self.proposals
        return [p for p in self.proposals if self.db_lookup(p.key)[1] == 0]

    def _fill_ids(self) -> None:
        shown = self._visible()
        mono = mono_font()
        self.ids.setRowCount(len(shown))
        for row, p in enumerate(shown):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check.setCheckState(Qt.CheckState.Unchecked if p.reliability == "pocos datos" else Qt.CheckState.Checked)
            check.setData(_ROLE_KEY, p.key)
            name, _ = self.db_lookup(p.key)
            cells = [check, QTableWidgetItem(format_id(*p.key)), QTableWidgetItem(name), QTableWidgetItem(f"{p.frames:,}"),
                     QTableWidgetItem(p.reliability), QTableWidgetItem(p.summary())]
            cells[1].setFont(mono)
            cells[3].setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            color = {"pocos datos": C.WARN, "alta": C.OK}.get(p.reliability)
            if color:
                cells[4].setForeground(QBrush(QColor(color)))
            for col, item in enumerate(cells):
                self.ids.setItem(row, col, item)
        hidden = len(self.proposals) - len(shown)
        self.status.setText(
            f"{len(shown)} IDs con propuesta" + (f" · {hidden} ya definidos en el DBC, ocultos" if hidden else "")
            + " · fiabilidad: «pocos datos» < 200 tramas, «alta» ≥ 3000. Doble clic: ir al ID."
        )
        if shown:
            self.ids.selectRow(0)
        else:
            self.signals.setRowCount(0)

    def _fill_signals(self) -> None:
        rows = self.ids.selectionModel().selectedRows()
        shown = self._visible()
        if not rows or rows[0].row() >= len(shown):
            self.signals.setRowCount(0)
            return
        p = shown[rows[0].row()]
        mono = mono_font()
        self.signals.setRowCount(len(p.signals))
        for row, s in enumerate(sorted(p.signals, key=lambda s: s.positions[0])):
            bits = bit_label(s.positions[0]) if s.length == 1 else f"{bit_label(s.positions[0])} → {bit_label(s.positions[-1])}"
            cells = [signal_name(s), KIND_LABEL[s.kind] + (f" · {s.note}" if s.note else ""), bits, str(s.length),
                     "—" if s.length == 1 else ("Intel" if s.little_endian else "Motorola"),
                     "con signo" if s.signed else "sin signo"]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (0, 2):
                    item.setFont(mono)
                self.signals.setItem(row, col, item)

    # ------------------------------------------------------------- acciones
    def _checked(self) -> list[Proposal]:
        shown = self._visible()
        return [shown[r] for r in range(self.ids.rowCount())
                if self.ids.item(r, 0).checkState() == Qt.CheckState.Checked]

    def _emit_add(self) -> None:
        chosen = self._checked()
        if chosen:
            self.addRequested.emit(chosen)

    def _on_double_click(self, row: int, _column: int) -> None:
        item = self.ids.item(row, 0)
        if item is not None:
            arb, ext = item.data(_ROLE_KEY)
            self.idActivated.emit(int(arb), bool(ext))
