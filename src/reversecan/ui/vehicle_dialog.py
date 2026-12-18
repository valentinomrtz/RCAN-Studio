"""Diálogo «Reconocer vehículo»: qué DBC de opendbc encaja con la captura, y cargarlo con un clic."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.store import MessageStore
from ..core.vehicle_id import (
    VehicleMatch,
    catalog_license,
    family,
    identify,
    is_match,
    load_catalog,
    near_matches,
    observations_from_store,
    verdict,
)
from .theme import mono_font

COLUMNS = ("DBC", "Marca", "IDs definidos", "IDs de la captura", "Bits explicados", "Contadores", "Puntuación")


class VehicleDialog(QDialog):
    loadRequested = Signal(str)  # nombre del DBC del catálogo

    def __init__(self, store: MessageStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Reconocer vehículo")
        self.resize(940, 520)
        self.store = store
        self.matches: list[VehicleMatch] = []
        source, catalog = load_catalog()

        intro = QLabel(
            f"Compara la captura con los {len(catalog)} DBC del catálogo opendbc: qué IDs define cada uno, con qué "
            "longitud, si sus señales explican los bits que cambian y si sus contadores avanzan. Si el coche está "
            "en el catálogo, cargas su DBC y la captura se decodifica al momento."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.verdict = QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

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
        self.table.cellDoubleClicked.connect(lambda *_: self._load())
        self.table.itemSelectionChanged.connect(lambda: self.btn_load.setEnabled(bool(self._selected())))

        credit = QLabel(f"Catálogo: {source}, licencia MIT.")
        credit.setObjectName("muted")
        btn_license = QPushButton("Licencia")
        btn_license.clicked.connect(lambda: QMessageBox.information(self, "Licencia de opendbc", catalog_license()))
        btn_refresh = QPushButton("Volver a comparar")
        btn_refresh.clicked.connect(self.refresh)
        self.btn_load = QPushButton("Cargar DBC")
        self.btn_load.setObjectName("primary")
        self.btn_load.setEnabled(False)
        self.btn_load.clicked.connect(self._load)
        bottom = QHBoxLayout()
        bottom.addWidget(credit)
        bottom.addWidget(btn_license)
        bottom.addStretch(1)
        bottom.addWidget(btn_refresh)
        bottom.addWidget(self.btn_load)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.verdict)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        self.matches = identify(observations_from_store(self.store), limit=15)
        self.verdict.setText(verdict(self.matches))
        near = {m.dbc for m in near_matches(self.matches)} if is_match(self.matches) else set()
        mono = mono_font()
        self.table.setRowCount(len(self.matches))
        for row, m in enumerate(self.matches):
            counters = f"{m.counters_ok}/{m.counters_checked}" if m.counters_checked else "—"
            cells = [m.dbc, family(m.brand).capitalize(), str(m.matched), f"{m.coverage:.0%}", f"{m.explained:.0%}",
                     counters, f"{m.score:.2f}"]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setFont(mono)
                    if m.dbc in near:
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        if is_match(self.matches):
            self.table.selectRow(0)

    def _selected(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        return self.matches[rows[0].row()].dbc if rows and rows[0].row() < len(self.matches) else ""

    def _load(self) -> None:
        name = self._selected()
        if name:
            self.loadRequested.emit(name)
