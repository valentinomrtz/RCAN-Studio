"""Ventana principal de ReverseCAN Studio."""

from __future__ import annotations

import queue
import time
from pathlib import Path

from PySide6.QtCore import QItemSelection, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.aim_formats import write_aim_csv
from ..core.dbc import SignalDatabase
from ..core.frame import CanFrame, MessageKey
from ..core.sources import FrameSource, Recorder, SessionMetadata, SourceConfig, SourceKind, create_source
from ..core.store import MessageStore
from .dialogs import (
    AIM_CSV_FILTER,
    LOG_FILTER,
    RECORD_FILTERS,
    ConnectDialog,
    NewSignalDialog,
    RecordDialog,
    TransmitPanel,
)
from .inspector import Inspector
from .models import ByteDelegate, IdFilterProxy, MessageTableModel, PlaceholderTable, TraceTableModel
from .plot import PlotPanel
from .stats import BusStatistics
from .streamer_panel import StreamerPanel
from .theme import C, app_icon, apply_theme, icon

UI_INTERVAL_MS = 50  # 20 Hz
MAX_DRAIN = 50_000
EXAMPLE_DBC = Path(__file__).resolve().parents[3] / "examples" / "demo_vehicle.dbc"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ReverseCAN Studio")
        self.setWindowIcon(app_icon())
        self.resize(1480, 900)

        self.store = MessageStore()
        self.source: FrameSource | None = None
        self.recorder: Recorder | None = None
        self._rec_err0 = 0
        self.db: SignalDatabase | None = None
        self.paused = False
        self.selected_key: MessageKey | None = None
        self._fps_frames = 0
        self._last_bits = 0
        self._prev_counts = (0, 0, 0, 0)
        self._fps_t = time.perf_counter()
        self._tick = 0

        self._build_models()
        self._build_ui()
        self._build_actions()
        self._build_statusbar()
        self._update_state()
        self.retheme()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_tick)
        self.timer.start(UI_INTERVAL_MS)

        settings = QSettings()
        if settings.value("win/geometry"):
            self.restoreGeometry(settings.value("win/geometry"))
            self.restoreState(settings.value("win/state"))

    # ------------------------------------------------------------- construcción
    def _build_models(self) -> None:
        self.msg_model = MessageTableModel(self.store)
        self.msg_proxy = IdFilterProxy(MessageTableModel.COL_ID, MessageTableModel.COL_NAME, self)
        self.msg_proxy.setSourceModel(self.msg_model)
        self.msg_proxy.setDynamicSortFilter(False)  # se reordena 1 vez/s, no en cada refresco
        self.trace_model = TraceTableModel(self.store)
        self.trace_proxy = IdFilterProxy(TraceTableModel.COL_ID, TraceTableModel.COL_NAME, self)
        self.trace_proxy.setSourceModel(self.trace_model)

    def _table(self, model, placeholder: str = "") -> QTableView:
        view = PlaceholderTable(placeholder)
        view.setModel(model)
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setAlternatingRowColors(True)
        view.setShowGrid(False)
        view.setWordWrap(False)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.verticalHeader().setVisible(False)
        view.verticalHeader().setDefaultSectionSize(22)
        view.horizontalHeader().setHighlightSections(False)
        view.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        view.horizontalHeader().setMinimumSectionSize(36)
        return view

    def _build_ui(self) -> None:
        hint = "Sin conexión  —  Bus › Conectar (Ctrl+K) o Bus › Simulador"
        # Lista de mensajes por ID
        self.msg_view = self._table(self.msg_proxy, hint)
        self.msg_view.setSortingEnabled(True)
        self.msg_view.sortByColumn(MessageTableModel.COL_ID, Qt.SortOrder.AscendingOrder)
        self.msg_view.setItemDelegateForColumn(MessageTableModel.COL_DATA, ByteDelegate(self.store, self))
        for col, width in ((0, 84), (1, 130), (2, 36), (3, 250), (4, 70), (5, 64), (6, 64), (7, 72), (8, 66), (9, 72)):
            self.msg_view.setColumnWidth(col, width)
        self.msg_view.horizontalHeader().setSectionResizeMode(MessageTableModel.COL_DATA, QHeaderView.ResizeMode.Stretch)
        self.msg_view.selectionModel().selectionChanged.connect(self._on_msg_selected)

        # Traza cronológica
        self.trace_view = self._table(self.trace_proxy, hint)
        self.trace_view.setItemDelegateForColumn(TraceTableModel.COL_DATA, ByteDelegate(self.store, self))
        for col, width in ((0, 86), (1, 64), (2, 32), (3, 48), (4, 84), (5, 52), (6, 36), (7, 250), (8, 130)):
            self.trace_view.setColumnWidth(col, width)
        self.trace_view.horizontalHeader().setStretchLastSection(True)
        self.trace_view.selectionModel().selectionChanged.connect(self._on_trace_selected)
        self.trace_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.trace_view.customContextMenuRequested.connect(self._trace_menu)
        trace_page = QWidget()
        tl = QVBoxLayout(trace_page)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        tl.addWidget(self.trace_view, 1)
        foot = QFrame()
        foot.setObjectName("footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(8, 3, 8, 3)
        self.autoscroll = QCheckBox("Auto-scroll")
        self.autoscroll.setChecked(True)
        fl.addWidget(self.autoscroll)
        fl.addSpacing(12)
        fl.addWidget(QLabel("Tiempo"))
        self.time_format = QComboBox()
        self.time_format.addItems(TraceTableModel.TIME_FORMATS)
        self.time_format.currentIndexChanged.connect(self.trace_model.set_time_format)
        fl.addWidget(self.time_format)
        fl.addStretch(1)
        self.trace_info = QLabel("")
        self.trace_info.setObjectName("muted")
        fl.addWidget(self.trace_info)
        tl.addWidget(foot)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.addTab(self.msg_view, "Mensajes")
        self.tabs.addTab(trace_page, "Traza")

        # Panel derecho: inspector + gráfica
        self.inspector = Inspector(self.store)
        self.plot = PlotPanel(self.store)
        self.inspector.byteToggled.connect(self._on_byte_toggled)
        self.inspector.signalToggled.connect(self._on_signal_toggled)
        self.inspector.createSignal.connect(self._on_create_signal)
        self.plot.seriesChanged.connect(self._sync_plot_marks)

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.inspector)
        right.addWidget(self.plot)
        right.setSizes([520, 340])

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        self.ref_banner = QLabel("")
        self.ref_banner.setObjectName("refBanner")
        self.ref_banner.hide()
        ll.addWidget(self.ref_banner)
        ll.addWidget(self.tabs, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setSizes([700, 900])
        self.splitter.setChildrenCollapsible(False)
        self.setCentralWidget(self.splitter)

        # Transmisión (dock inferior)
        self.tx_panel = TransmitPanel()
        self.tx_panel.sendRequested.connect(self._on_send)
        self.tx_dock = QDockWidget("Transmitir", self)
        self.tx_dock.setObjectName("txDock")
        self.tx_dock.setWidget(self.tx_panel)
        self.tx_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.tx_dock)
        self.tx_dock.hide()

        self.stats_panel = BusStatistics()
        self.stats_dock = QDockWidget("Estadísticas del bus", self)
        self.stats_dock.setObjectName("statsDock")
        self.stats_dock.setWidget(self.stats_panel)
        self.stats_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.stats_dock)
        self.stats_dock.hide()
        self.tabifyDockWidget(self.tx_dock, self.stats_dock)

        self.streamer_panel = StreamerPanel()
        self.streamer_dock = QDockWidget("Streamer", self)
        self.streamer_dock.setObjectName("streamerDock")
        self.streamer_dock.setWidget(self.streamer_panel)
        self.streamer_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable
        )
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.streamer_dock)
        self.streamer_dock.hide()
        self.tabifyDockWidget(self.tx_dock, self.streamer_dock)
        self.stats_dock.visibilityChanged.connect(
            lambda v: v and QTimer.singleShot(0, lambda: self.resizeDocks([self.stats_dock], [200], Qt.Orientation.Vertical))
        )
        self._apply_db_columns()

    def _apply_db_columns(self) -> None:
        no_db = self.db is None
        self.msg_view.setColumnHidden(MessageTableModel.COL_NAME, no_db)
        self.trace_view.setColumnHidden(TraceTableModel.COL_NAME, no_db)

    def _build_actions(self) -> None:
        def act(text, icon_name=None, slot=None, shortcut=None, tip=None, checkable=False, color="muted"):
            a = QAction(icon(icon_name, C.DANGER if color == "danger" else C.MUTED), text, self) if icon_name else QAction(text, self)
            if slot:
                a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip((tip or text) + (f"  ({shortcut})" if shortcut else ""))
            a.setCheckable(checkable)
            if icon_name:
                self._themed_icons.append((a, icon_name, color))
            return a

        self._themed_icons: list[tuple[QAction, str, str]] = []

        self.a_connect = act("Conectar…", "plug", self.connect_dialog, "Ctrl+K", "Conectar a una fuente CAN")
        self.a_sim = act("Simulador", "cpu", self.quick_simulator, None, "Arrancar el vehículo simulado")
        self.a_disconnect = act("Desconectar", "unplug", self.disconnect_source, "Ctrl+Shift+K", "Cerrar la fuente actual")
        self.a_pause = act("Pausar", "pause", self.toggle_pause, "Space", "Congelar la vista", checkable=True)
        self.a_clear = act("Limpiar", "trash", self.clear_data, "Ctrl+L", "Vaciar estadísticas, traza y gráficas")
        self.a_open_log = act("Abrir log…", "folder", self.open_log, "Ctrl+O", "Reproducir un fichero de log")
        self.a_record = act("Grabar", "record", self.toggle_record, "Ctrl+R", "Grabar tramas a fichero", checkable=True, color="danger")
        self.a_dbc = act("Cargar DBC…", "database", self.load_dbc, "Ctrl+D", "Cargar base de datos de señales")
        self.a_export = act("Exportar traza…", "export", self.export_trace, "Ctrl+E", "Guardar la traza")
        self.a_tx = self.tx_dock.toggleViewAction()
        self.a_tx.setText("Transmitir")
        self.a_tx.setShortcut(QKeySequence("Ctrl+T"))
        self.a_tx.setToolTip("Panel de transmisión  (Ctrl+T)")
        self.a_stats = self.stats_dock.toggleViewAction()
        self.a_stats.setText("Estadísticas del bus")
        self.a_stats.setShortcut(QKeySequence("Ctrl+B"))
        self.a_stats.setToolTip("Estadísticas del bus  (Ctrl+B)")
        self._themed_icons += [(self.a_tx, "send", "muted"), (self.a_stats, "stats", "muted")]
        self.a_streamer = self.streamer_dock.toggleViewAction()
        self.a_streamer.setText("Streamer (reinyectar grabación)")
        self.a_streamer.setShortcut(QKeySequence("Ctrl+Shift+T"))
        self.a_ref = act("Fijar referencia", "notch", self.set_reference, "N",
                         "Marcar lo que cambia ahora como ruido; después se resalta solo lo nuevo")
        self.a_unref = act("Quitar referencia", "unnotch", self.clear_reference, "Shift+N")
        self.a_ref_only = act("Solo IDs con cambios nuevos", None, self._on_ref_only, "Ctrl+Shift+N", checkable=True)
        self.a_save_dbc = act("Guardar DBC como…", None, self.save_dbc, "Ctrl+S")

        tb = QToolBar("Principal")
        tb.setObjectName("mainToolbar")
        tb.setMovable(False)
        tb.setIconSize(QSize(15, 15))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.addToolBar(tb)
        for a in (self.a_connect, self.a_disconnect, self.a_sim, None, self.a_pause, self.a_clear, None,
                  self.a_ref, self.a_unref, None, self.a_record, self.a_open_log, self.a_dbc, None, self.a_tx, self.a_stats):
            tb.addSeparator() if a is None else tb.addAction(a)
        spacer = QWidget()
        spacer.setStyleSheet("background: transparent;")
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtro: c4, 1a0, -25")
        self.filter.setToolTip("IDs separados por comas; prefijo - para excluir; texto para buscar por nombre DBC")
        self.filter.setClearButtonEnabled(True)
        self.filter.setFixedWidth(200)
        self.filter.textChanged.connect(self._on_filter)
        tb.addWidget(self.filter)
        focus = QAction(self)
        focus.setShortcut(QKeySequence("Ctrl+F"))
        focus.triggered.connect(lambda: (self.filter.setFocus(), self.filter.selectAll()))
        self.addAction(focus)

        m = self.menuBar()
        f = m.addMenu("&Archivo")
        f.addAction(self.a_open_log)
        f.addAction(self.a_dbc)
        demo = QAction("Cargar DBC de ejemplo", self, triggered=self.load_demo_dbc)
        demo.setEnabled(EXAMPLE_DBC.is_file())
        f.addAction(demo)
        f.addAction(self.a_save_dbc)
        f.addSeparator()
        f.addAction(self.a_record)
        f.addAction(self.a_export)
        f.addSeparator()
        f.addAction(QAction("Salir", self, shortcut=QKeySequence("Ctrl+Q"), triggered=self.close))
        b = m.addMenu("&Bus")
        for a in (self.a_connect, self.a_sim, self.a_disconnect, None, self.a_pause, self.a_clear):
            b.addSeparator() if a is None else b.addAction(a)
        an = m.addMenu("A&nálisis")
        for a in (self.a_ref, self.a_unref, self.a_ref_only, None, self.a_stats):
            an.addSeparator() if a is None else an.addAction(a)
        v = m.addMenu("&Ver")
        v.addAction(self.a_tx)
        v.addAction(self.a_streamer)
        theme_menu = v.addMenu("Tema")
        group = QActionGroup(self)
        current = str(QSettings().value("ui/theme", "system"))
        for key, label in (("system", "Según el sistema"), ("light", "Claro"), ("dark", "Oscuro")):
            a = QAction(label, self, checkable=True)
            a.setChecked(key == current)
            a.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            group.addAction(a)
            theme_menu.addAction(a)
        v.addSeparator()
        v.addAction(QAction("Mensajes", self, shortcut=QKeySequence("Ctrl+1"), triggered=lambda: self.tabs.setCurrentIndex(0)))
        v.addAction(QAction("Traza", self, shortcut=QKeySequence("Ctrl+2"), triggered=lambda: self.tabs.setCurrentIndex(1)))
        h = m.addMenu("A&yuda")
        h.addAction(QAction("Guía rápida", self, triggered=self.show_help, shortcut=QKeySequence("F1")))
        h.addAction(QAction("Acerca de", self, triggered=self.show_about))

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.st_source = QLabel("Desconectado")
        self.st_rec = QLabel("")
        self.st_rate = QLabel("0 tramas/s")
        self.st_load = QLabel("Carga —")
        self.st_total = QLabel("0 tramas")
        self.st_ids = QLabel("0 IDs")
        self.st_dbc = QLabel("Sin DBC")
        self.st_err = QLabel("Errores 0")
        self.st_err.setToolTip("Tramas de error / remotas recibidas")
        sb.addWidget(self.st_source, 1)
        self.st_rec.hide()
        for w in (self.st_rec, self.st_rate, self.st_load, self.st_err, self.st_total, self.st_ids, self.st_dbc):
            w.setObjectName("seg")
            sb.addPermanentWidget(w)

    # ----------------------------------------------------------------- acciones
    def quick_simulator(self) -> None:
        self.start_source(SourceConfig(kind=SourceKind.SIMULATOR))

    def connect_dialog(self, initial: SourceKind | None = None) -> None:
        dlg = ConnectDialog(self, initial if isinstance(initial, SourceKind) else None)
        if dlg.exec():
            self.start_source(dlg.config())

    def open_log(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Abrir log CAN", "", LOG_FILTER)
        if path:
            self.start_source(SourceConfig(kind=SourceKind.LOGFILE, log_path=path, replay_speed=0.0))

    def start_source(self, config: SourceConfig) -> None:
        self.disconnect_source()
        source = create_source(config)
        try:
            source.start()
        except Exception as exc:  # noqa: BLE001 - se muestra al usuario
            QMessageBox.critical(
                self,
                "No se pudo conectar",
                f"<b>{config.describe()}</b><br><br>{type(exc).__name__}: {exc}<br><br>"
                "Comprueba el driver del fabricante, el canal y que la interfaz no esté en uso por otro programa.",
            )
            return
        self.clear_data()
        self.source = source
        self._update_state()
        self.statusBar().showMessage(f"Conectado: {config.describe()}", 4000)

    def disconnect_source(self) -> None:
        source = self.source
        # Primero se detiene todo lo que transmite, luego se cierra el bus.
        self.tx_panel.stop()
        self.streamer_panel.stop()
        if source is not None:
            try:
                source.stop()
                self._drain(report_errors=False)  # recoger lo pendiente
            except Exception as exc:  # noqa: BLE001
                self.statusBar().showMessage(f"Error al cerrar la fuente: {exc}", 8000)
            finally:
                self.source = None
        self.tx_panel.stop()
        self.streamer_panel.stop()
        self._update_state()

    def toggle_pause(self, checked: bool) -> None:
        self.paused = checked
        self.a_pause.setText("Reanudar" if checked else "Pausar")
        self.a_pause.setIcon(icon("play" if checked else "pause"))
        self._themed_icons = [t for t in self._themed_icons if t[0] is not self.a_pause]
        self._themed_icons.append((self.a_pause, "play" if checked else "pause", "muted"))
        self._update_state()

    def clear_data(self) -> None:
        self.store.clear()
        self.msg_model.reset()
        self.trace_model.clear()
        self.plot.reset_data()
        self.selected_key = None
        self.inspector.set_key(None)
        self.trace_model.set_time_reference(None)
        src = getattr(self, "source", None)
        self._prev_counts = (0, 0, src.error_frames if src else 0, src.remote_frames if src else 0)
        if hasattr(self, "ref_banner"):
            self._update_ref_banner()

    def load_dbc(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Cargar base de datos", str(EXAMPLE_DBC.parent), "Bases de datos (*.dbc *.kcd *.sym *.arxml);;Todos (*.*)"
        )
        if path:
            self._set_dbc(path)

    def load_demo_dbc(self) -> None:
        self._set_dbc(str(EXAMPLE_DBC))

    def _set_dbc(self, path: str) -> None:
        if not self._confirm_discard_dbc():
            return
        try:
            db = SignalDatabase(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "DBC no válido", f"No se pudo cargar {Path(path).name}:\n\n{exc}")
            return
        self._install_db(db)

    def _install_db(self, db: SignalDatabase) -> None:
        self.db = db
        for target in (self.msg_model, self.trace_model, self.plot):
            target.set_database(db)
        self.inspector.set_database(db)
        self.msg_proxy.invalidate()
        self.trace_proxy.invalidate()
        self._update_dbc_label()
        self._apply_db_columns()
        self._sync_plot_marks()

    def _update_dbc_label(self) -> None:
        if self.db is None:
            self.st_dbc.setText("Sin DBC")
            return
        self.st_dbc.setText(f"{self.db.name}{' *' if self.db.modified else ''} ({len(self.db)})")
        self.st_dbc.setToolTip("Hay señales sin guardar (Ctrl+S)" if self.db.modified else (self.db.path or ""))

    def _confirm_discard_dbc(self) -> bool:
        if not (self.db and self.db.modified):
            return True
        answer = QMessageBox.question(
            self, "Señales sin guardar", f"{self.db.name} tiene señales sin guardar. ¿Guardarlas?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_dbc()
        return answer == QMessageBox.StandardButton.Discard

    def save_dbc(self) -> bool:
        if self.db is None:
            QMessageBox.information(self, "Guardar DBC", "No hay ninguna base de datos que guardar.")
            return False
        default = self.db.path if self.db.path and self.db.path.lower().endswith(".dbc") else "senales.dbc"
        path, _ = QFileDialog.getSaveFileName(self, "Guardar DBC", default, "DBC (*.dbc);;KCD (*.kcd)")
        if not path:
            return False
        try:
            self.db.save(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Error al guardar", str(exc))
            return False
        self._update_dbc_label()
        self.statusBar().showMessage(f"Guardado {path}", 5000)
        return True

    def _on_create_signal(self, a: tuple, b: tuple) -> None:
        stats = self.store.messages.get(self.selected_key) if self.selected_key else None
        if stats is None:
            return
        from ..core.frame import format_id

        dlg = NewSignalDialog(self, format_id(*stats.key) + "h", a, b, stats.data)
        if not dlg.exec():
            return
        if self.db is None:
            self._install_db(SignalDatabase())
        try:
            self.db.add_signal(stats.key, stats.dlc, **dlg.values())
        except Exception as exc:  # noqa: BLE001 - ValueError o errores de cantools
            QMessageBox.warning(self, "No se pudo crear la señal", str(exc))
            return
        self.inspector.set_database(self.db)
        self.msg_model.refresh()
        self.msg_proxy.invalidate()
        self._apply_db_columns()
        self._update_dbc_label()
        self.plot.set_signal(stats.key, dlg.values()["name"], True)
        self._sync_plot_marks()

    # ---------------------------------------------------------- referencia
    def set_reference(self) -> None:
        self.store.set_reference()
        self._update_ref_banner()
        self.statusBar().showMessage("Referencia fijada: los bits que cambiaban hasta ahora se ignoran", 5000)

    def clear_reference(self) -> None:
        self.store.clear_reference()
        if self.a_ref_only.isChecked():
            self.a_ref_only.setChecked(False)
            self._on_ref_only(False)
        self._update_ref_banner()

    def _on_ref_only(self, enabled: bool) -> None:
        if enabled and not self.store.has_reference:
            self.store.set_reference()
        self.msg_proxy.set_ref_only(enabled)
        self._update_ref_banner()

    def _update_ref_banner(self) -> None:
        if not self.store.has_reference:
            self.ref_banner.hide()
            return
        t = self.store.relative(self.store.reference_ts or 0.0)
        changed = sum(1 for st in self.store.messages.values() if st.new_since_ref or st.bytes_changed_since_ref())
        extra = "  ·  mostrando solo esos IDs" if self.msg_proxy.ref_only else ""
        self.ref_banner.setText(
            f"Referencia en t = {t:.2f} s  ·  {changed} IDs con cambios nuevos{extra}  ·  Shift+N para quitarla"
        )
        self.ref_banner.show()

    # ------------------------------------------------------------- traza
    def _trace_menu(self, pos) -> None:
        idx = self.trace_view.indexAt(pos)
        menu = QMenu(self)
        frame = self.trace_model.frame_at(self.trace_proxy.mapToSource(idx).row()) if idx.isValid() else None
        a_set = menu.addAction("Fijar referencia de tiempo aquí")
        a_set.setEnabled(frame is not None)
        a_clr = menu.addAction("Quitar referencia de tiempo")
        a_clr.setEnabled(self.trace_model.time_ref is not None)
        chosen = menu.exec(self.trace_view.viewport().mapToGlobal(pos))
        if chosen is a_set and frame is not None:
            self.autoscroll.setChecked(False)
            self.trace_model.set_time_reference(frame.timestamp)
            self.time_format.blockSignals(True)
            self.time_format.setCurrentIndex(2)
            self.time_format.blockSignals(False)
        elif chosen is a_clr:
            self.trace_model.set_time_reference(None)
            self.time_format.setCurrentIndex(0)

    # ------------------------------------------------------------- tema
    def set_theme(self, mode: str) -> None:
        QSettings().setValue("ui/theme", mode)
        apply_theme(QApplication.instance(), mode)
        self.retheme()

    def retheme(self) -> None:
        for action, name, color in self._themed_icons:
            action.setIcon(icon(name, C.DANGER if color == "danger" else C.MUTED))
        self.plot.apply_theme()
        self.inspector.restyle()
        self.stats_panel.update()
        self.msg_model.refresh()
        self._update_state()

    def toggle_record(self, checked: bool) -> None:
        if not checked:
            if self.recorder:
                rec = self.recorder
                self.recorder = None
                if self.source is not None:
                    rec.note_errors(max(0, self.source.error_frames - self._rec_err0))
                rec.close()
                self.statusBar().showMessage(f"Grabación guardada: {rec.path} ({rec.count} tramas)", 6000)
            self._update_state()
            return
        default = f"captura_{time.strftime('%Y-%m-%d_%H-%M-%S')}.asc"
        filters = [f for f in RECORD_FILTERS if f != AIM_CSV_FILTER]  # la grabación en vivo usa python-can
        path, _ = QFileDialog.getSaveFileName(self, "Grabar en…", default, ";;".join(filters))
        if not path:
            self.a_record.setChecked(False)
            return
        dlg = RecordDialog(self)
        if dlg.exec() != RecordDialog.DialogCode.Accepted:
            self.a_record.setChecked(False)
            return
        opts = dlg.values()
        src = self.source
        cfg = src.config if src is not None else None
        meta = SessionMetadata(
            source=cfg.describe() if cfg else "",
            interface=cfg.interface if cfg and cfg.kind is SourceKind.HARDWARE else (cfg.kind.value if cfg else ""),
            channel=cfg.channel if cfg and cfg.kind is SourceKind.HARDWARE else "",
            bitrate=cfg.bitrate if cfg else 0,
            read_only=cfg.read_only if cfg else True,
            vehicle=opts["vehicle"],
            project=opts["project"],
            comment=opts["comment"],
        )
        self._rec_err0 = src.error_frames if src is not None else 0
        try:
            self.recorder = Recorder(
                path, metadata=meta, stop_after_s=opts["stop_after_s"], stop_after_frames=opts["stop_after_frames"]
            )
        except Exception as exc:  # noqa: BLE001
            self.a_record.setChecked(False)
            QMessageBox.critical(self, "No se pudo grabar", str(exc))
            return
        self._update_state()

    def export_trace(self) -> None:
        frames = self.trace_model.frames()
        if not frames:
            QMessageBox.information(self, "Exportar", "La traza está vacía.")
            return
        path, chosen = QFileDialog.getSaveFileName(
            self, "Exportar traza", f"traza_{time.strftime('%Y-%m-%d_%H-%M-%S')}.asc", ";;".join(RECORD_FILTERS)
        )
        if not path:
            return
        if chosen == AIM_CSV_FILTER:
            try:
                n = write_aim_csv(path, frames)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.critical(self, "Exportar", str(exc))
                return
            self.statusBar().showMessage(f"Traza exportada en formato AiM: {path} ({n} tramas)", 6000)
            return
        try:
            rec = Recorder(path)
            try:
                rec.write(frames)
            finally:
                rec.close()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Error al exportar", str(exc))
            return
        self.statusBar().showMessage(f"Exportadas {len(frames)} tramas a {path}", 6000)

    # ---------------------------------------------------------------- eventos UI
    def _on_filter(self, text: str) -> None:
        self.msg_proxy.set_filter_text(text)
        self.trace_proxy.set_filter_text(text)

    def _on_msg_selected(self, selected: QItemSelection, _deselected) -> None:
        idx = selected.indexes()
        if not idx:
            return
        key = self.msg_model.key_at(self.msg_proxy.mapToSource(idx[0]).row())
        self._select_key(key)

    def _on_trace_selected(self, selected: QItemSelection, _deselected) -> None:
        idx = selected.indexes()
        if not idx:
            return
        frame = self.trace_model.frame_at(self.trace_proxy.mapToSource(idx[0]).row())
        if frame is not None:
            self._select_key(frame.key)

    def _select_key(self, key: MessageKey | None) -> None:
        self.selected_key = key
        self.inspector.set_key(key)
        self._sync_plot_marks()

    def _on_byte_toggled(self, index: int) -> None:
        if self.selected_key is not None:
            self.plot.toggle_byte(self.selected_key, index)

    def _on_signal_toggled(self, name: str, enabled: bool) -> None:
        if self.selected_key is not None:
            self.plot.set_signal(self.selected_key, name, enabled)

    def _sync_plot_marks(self) -> None:
        self.inspector.set_plotted(*self.plot.colors_for(self.selected_key))

    def _on_send(self, frame: CanFrame) -> None:
        if self.source is None or not self.source.can_transmit:
            return
        try:
            self.source.send(frame)
        except Exception as exc:  # noqa: BLE001
            self.tx_panel.stop()
            self.tx_panel.status.setText(str(exc))

    # ------------------------------------------------------------- bucle de datos
    def _drain(self, report_errors: bool = True) -> list[CanFrame]:
        source = self.source
        if source is None:
            return []
        q = source.frames
        frames: list[CanFrame] = []
        try:
            while len(frames) < MAX_DRAIN:
                frames.append(q.get_nowait())
        except queue.Empty:
            pass
        while True:
            try:
                kind, text = source.events.get_nowait()
            except queue.Empty:
                break
            if kind == "error":
                if report_errors:
                    QTimer.singleShot(0, lambda t=text, s=source: self._on_source_error(s, t))
            else:
                self.statusBar().showMessage(text, 8000)
        if not frames:
            return frames
        if self.recorder is not None:
            try:
                self.recorder.write(frames)
            except Exception as exc:  # noqa: BLE001
                self.a_record.setChecked(False)
                self.toggle_record(False)
                QTimer.singleShot(0, lambda e=str(exc): QMessageBox.critical(self, "Error de grabación", e))
            else:
                if self.recorder.stopped:  # condición de parada cumplida (tiempo o nº de tramas)
                    self.a_record.setChecked(False)
                    self.toggle_record(False)
        if not self.paused:
            new_keys = self.store.ingest(frames)
            self.msg_model.add_keys(new_keys)
            self.trace_model.append(frames)
            self.plot.feed(frames)
            self._fps_frames += len(frames)
        return frames

    def _on_source_error(self, source: FrameSource, text: str) -> None:
        if source is not self.source:
            return  # error de una fuente anterior ya cerrada
        self.disconnect_source()
        QMessageBox.critical(self, "Error en la fuente", text)

    def _on_tick(self) -> None:
        self._drain()
        self._tick += 1
        if self.paused:
            return
        self.msg_model.refresh()
        self.inspector.refresh()
        if self.autoscroll.isChecked() and self.tabs.currentIndex() == 1:
            self.trace_view.scrollToBottom()
        if self._tick % 2 == 0:
            self.plot.redraw()
        if self.selected_key is None and self.msg_proxy.rowCount() and self.tabs.currentIndex() == 0:
            self.msg_view.selectRow(0)
        now = time.perf_counter()
        if now - self._fps_t >= 1.0:
            self._update_rates(now)

    def _update_rates(self, now: float) -> None:
        elapsed = now - self._fps_t
        fps = self._fps_frames / elapsed
        bits = max(0, self.store.total_bits - self._last_bits)
        self._last_bits = self.store.total_bits
        self._fps_t = now
        self._fps_frames = 0
        self.st_rate.setText(f"{fps:,.0f} tramas/s".replace(",", "."))
        bitrate = self.source.bitrate if self.source and self.source.config.kind is SourceKind.HARDWARE else 500_000
        if self.source is not None and self.source.config.kind is not SourceKind.LOGFILE:
            self.st_load.setText(f"Carga {100 * bits / elapsed / bitrate:.1f} %")
        else:
            self.st_load.setText("Carga —")
        hh = self.msg_view.horizontalHeader()
        self.msg_proxy.sort(hh.sortIndicatorSection(), hh.sortIndicatorOrder())
        self.st_total.setText(f"{self.store.total_frames:,} tramas".replace(",", "."))
        self.st_ids.setText(f"{len(self.store.messages)} IDs")
        self.trace_info.setText(
            f"{self.trace_model.rowCount():,} / {self.trace_model.max_rows:,} tramas".replace(",", ".")
        )
        if self.recorder:
            self.st_rec.setText(f"REC  {self.recorder.count:,}".replace(",", "."))
        self._update_bus_stats(elapsed, bits)
        if self.store.has_reference:
            if self.msg_proxy.ref_only:
                self.msg_proxy.invalidateFilter()
            self._update_ref_banner()

    def _update_bus_stats(self, elapsed: float, bits: int) -> None:
        src = self.source
        errs = src.error_frames if src else 0
        rtr = src.remote_frames if src else 0
        total, ext = self.store.total_frames, self.store.ext_frames
        p_total, p_ext, p_err, p_rtr = self._prev_counts
        self._prev_counts = (total, ext, errs, rtr)
        self.st_err.setText(f"Errores {errs:,}".replace(",", "."))
        self.st_err.setStyleSheet(f"color:{C.DANGER};" if errs else "")
        if src is None or self.paused:
            return
        bitrate = src.bitrate if src.config.kind is SourceKind.HARDWARE else 500_000
        std_d = max(0, (total - ext) - (p_total - p_ext))
        values = {
            "std_rate": std_d / elapsed,
            "ext_rate": max(0, ext - p_ext) / elapsed,
            "err_rate": max(0, errs - p_err) / elapsed,
            "rtr_rate": max(0, rtr - p_rtr) / elapsed,
            "ids": float(len(self.store.messages)),
        }
        if src.config.kind is not SourceKind.LOGFILE:
            values["busload"] = 100 * bits / elapsed / bitrate
        totals = {"std_total": total - ext, "ext_total": ext, "err_total": errs, "rtr_total": rtr}
        state, ok = ("Error frames detectados", False) if errs > p_err else ("OK", True)
        self.stats_panel.update_second(values, totals, state, ok)

    def _update_state(self) -> None:
        connected = self.source is not None
        self.a_disconnect.setEnabled(connected)
        if connected:
            color = C.WARN if self.paused else C.OK
            text = self.source.config.describe() + ("   (en pausa)" if self.paused else "")
        else:
            color, text = C.FAINT, "Desconectado"
        self.st_source.setStyleSheet(f"color:{color};" if connected else "")
        self.st_source.setText(text)
        self.st_rec.setStyleSheet(f"color:{C.DANGER};")
        self.st_rec.setVisible(self.recorder is not None)
        if not self.recorder:
            self.st_rec.setText("")
        else:
            self.st_rec.setText("REC  0")
        can_tx = connected and self.source.can_transmit
        reason = "Sin conexión" if not connected else "La fuente actual no admite transmisión (solo lectura o log)"
        self.tx_panel.set_enabled(can_tx, reason)
        self.streamer_panel.set_source(self.source)

    # ----------------------------------------------------------------- diálogos
    def show_help(self) -> None:
        QMessageBox.information(
            self,
            "Guía rápida",
            "<h3>Flujo típico de ingeniería inversa</h3><ol>"
            "<li><b>Conecta</b> una interfaz o arranca el <b>Simulador</b>.</li>"
            "<li>En <b>Mensajes</b> verás un ID por fila. Los bytes que cambian se iluminan "
            f"(<span style='color:{C.UP}'>azul</span> sube, <span style='color:{C.DOWN}'>naranja</span> baja).</li>"
            "<li>Selecciona un ID: el <b>mapa de bits</b> muestra con qué frecuencia cambia cada bit. "
            "Los contadores aparecen como gradientes en los bits bajos; los checksums, en rojo en todo el byte.</li>"
            "<li>Provoca una acción física (pisar freno, girar volante…) y observa qué bytes reaccionan.</li>"
            "<li>Antes de la acción pulsa <b>N</b> (referencia): lo que ya cambiaba queda tachado y "
            "solo se resaltan los bits nuevos. <b>Ctrl+Shift+N</b> deja solo los IDs afectados.</li>"
            "<li>Haz clic en un byte para <b>graficarlo</b>; activa <b>Cursores Δ</b> para medir.</li>"
            "<li>La columna <b>rol</b> sugiere contadores (CNT), checksums (CHK), flags y constantes.</li>"
            "<li><b>Arrastra sobre los bits</b> para crear una señal y guárdala con <b>Ctrl+S</b>.</li></ol>"
            "<p><b>Filtro:</b> <code>c4, 1a0</code> muestra solo esos IDs; <code>-25</code> lo oculta.</p>"
            "<p><b>Traza:</b> clic derecho → fijar referencia de tiempo (*REF*).</p>"
            "<p><b>Atajos:</b> Ctrl+K conectar · Espacio pausar · Ctrl+L limpiar · N / Shift+N referencia · "
            "Ctrl+R grabar · Ctrl+D DBC · Ctrl+S guardar DBC · Ctrl+B estadísticas · Ctrl+T transmitir · Ctrl+F filtrar</p>",
        )

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "Acerca de ReverseCAN Studio",
            f"<h3>ReverseCAN Studio {__version__}</h3>"
            "<p>Herramienta de análisis e ingeniería inversa de bus CAN.</p>"
            "<p>Flujo inspirado en SavvyCAN (Sniffer), Cabana (mapa de bits y señales), "
            "Vector CANalyzer (estadísticas, cursores), PCAN-View y Wireshark (referencia de tiempo).</p>"
            "<p>Construida con PySide6, python-can, cantools y pyqtgraph.</p>",
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._confirm_discard_dbc():
            event.ignore()
            return
        self.streamer_panel.stop()
        self.disconnect_source()
        if self.recorder:
            self.recorder.close()
            self.recorder = None
        settings = QSettings()
        settings.setValue("win/geometry", self.saveGeometry())
        settings.setValue("win/state", self.saveState())
        super().closeEvent(event)
