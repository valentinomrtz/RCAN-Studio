"""Diálogo de conexión y panel de transmisión."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.frame import CanFrame, parse_hex_bytes
from ..core.sources import SourceConfig, SourceKind
from .theme import C, icon, mono_font

INTERFACES = {
    "pcan": ("PEAK PCAN-USB", "PCAN_USBBUS1"),
    "kvaser": ("Kvaser", "0"),
    "vector": ("Vector (CANcase, VN16xx)", "0"),
    "slcan": ("SLCAN / CANable / USBtin (serie)", "COM3"),
    "gs_usb": ("gs_usb / candleLight", "0"),
    "ixxat": ("IXXAT", "0"),
    "canalystii": ("CANalyst-II", "0"),
    "socketcan": ("SocketCAN (Linux)", "can0"),
    "virtual": ("Virtual (pruebas)", "test"),
}
BITRATES = (125_000, 250_000, 500_000, 1_000_000)
LOG_FILTER = "Logs CAN (*.asc *.blf *.log *.trc *.csv *.mf4 *.txt);;Todos (*.*)"


class ConnectDialog(QDialog):
    def __init__(self, parent=None, initial_kind: SourceKind | None = None):
        super().__init__(parent)
        self.setWindowTitle("Conectar fuente CAN")
        self.setMinimumWidth(520)
        self.settings = QSettings()

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        self.kind = QComboBox()
        self.kind.addItem(icon("cpu"), "Simulador (vehículo demo, sin hardware)", SourceKind.SIMULATOR)
        self.kind.addItem(icon("plug"), "Interfaz hardware (python-can)", SourceKind.HARDWARE)
        self.kind.addItem(icon("folder"), "Reproducir log (.asc, .blf, .log, .trc…)", SourceKind.LOGFILE)
        root.addWidget(self.kind)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._sim_page())
        self.pages.addWidget(self._hw_page())
        self.pages.addWidget(self._log_page())
        root.addWidget(self.pages)
        self.kind.currentIndexChanged.connect(self.pages.setCurrentIndex)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Conectar")
        ok.setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._load_settings()
        if initial_kind is not None:
            self.kind.setCurrentIndex(self.kind.findData(initial_kind))

    # Páginas -------------------------------------------------------------
    def _sim_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        text = QLabel(
            "Genera tráfico de un coche simulado a 500 kbit/s: dirección, motor, velocidad, freno, "
            "carrocería, un ID J1939 extendido y un heartbeat.<br><br>"
            "Incluye contadores, checksums y señales big/little endian. Carga "
            "<code>examples/demo_vehicle.dbc</code> para comprobar tus hipótesis."
        )
        text.setWordWrap(True)
        text.setObjectName("muted")
        lay.addWidget(text)
        lay.addStretch(1)
        return w

    def _hw_page(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 4, 0, 0)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.iface = QComboBox()
        for key, (label, _) in INTERFACES.items():
            self.iface.addItem(f"{label}  [{key}]", key)
        self.iface.currentIndexChanged.connect(self._on_iface)
        self.channel = QLineEdit()
        self.bitrate = QComboBox()
        for b in BITRATES:
            self.bitrate.addItem(f"{b // 1000} kbit/s", b)
        self.fd = QCheckBox("CAN FD")
        self.data_bitrate = QComboBox()
        for b in (1_000_000, 2_000_000, 4_000_000, 5_000_000, 8_000_000):
            self.data_bitrate.addItem(f"{b // 1_000_000} Mbit/s", b)
        self.data_bitrate.setEnabled(False)
        self.fd.toggled.connect(self.data_bitrate.setEnabled)
        fd_row = QHBoxLayout()
        fd_row.addWidget(self.fd)
        fd_row.addWidget(QLabel("Fase de datos"))
        fd_row.addWidget(self.data_bitrate, 1)
        self.read_only = QCheckBox("Solo lectura (bloquear transmisión)")
        self.read_only.setChecked(True)
        detect = QPushButton("Detectar interfaces…")
        detect.clicked.connect(self._detect)
        form.addRow("Interfaz", self.iface)
        form.addRow("Canal", self.channel)
        form.addRow("Bitrate", self.bitrate)
        form.addRow("", fd_row)
        form.addRow("", self.read_only)
        form.addRow("", detect)
        warn = QLabel("Transmitir en el bus de un vehículo real puede provocar comportamientos peligrosos.")
        warn.setWordWrap(True)
        warn.setStyleSheet(f"color:{C.WARN}; background: transparent;")
        form.addRow("", warn)
        return w

    def _log_page(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 4, 0, 0)
        row = QHBoxLayout()
        self.log_path = QLineEdit()
        self.log_path.setPlaceholderText("Ruta al fichero de log")
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.log_path, 1)
        row.addWidget(browse)
        self.speed = QComboBox()
        for text, value in (("Tiempo real (1×)", 1.0), ("2×", 2.0), ("10×", 10.0), ("Lo más rápido posible", 0.0)):
            self.speed.addItem(text, value)
        form.addRow("Fichero", row)
        form.addRow("Velocidad", self.speed)
        return w

    # Lógica --------------------------------------------------------------
    def _on_iface(self) -> None:
        key = self.iface.currentData()
        self.channel.setText(INTERFACES.get(key, ("", ""))[1])

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Abrir log CAN", self.log_path.text(), LOG_FILTER)
        if path:
            self.log_path.setText(path)

    def _detect(self) -> None:
        import can

        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            configs = can.detect_available_configs()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Detección", f"No se pudo detectar: {exc}")
            return
        finally:
            self.unsetCursor()
        if not configs:
            QMessageBox.information(self, "Detección", "No se ha encontrado ninguna interfaz disponible.")
            return
        lines = [f"• {c.get('interface')} — canal {c.get('channel')}" for c in configs[:20]]
        first = configs[0]
        idx = self.iface.findData(first.get("interface"))
        if idx >= 0:
            self.iface.setCurrentIndex(idx)
            self.channel.setText(str(first.get("channel")))
        QMessageBox.information(self, "Interfaces detectadas", "\n".join(lines))

    def _accept(self) -> None:
        cfg = self.config()
        if cfg.kind is SourceKind.LOGFILE and not cfg.log_path:
            QMessageBox.warning(self, "Falta el fichero", "Selecciona un fichero de log.")
            return
        self._save_settings()
        self.accept()

    def config(self) -> SourceConfig:
        return SourceConfig(
            kind=self.kind.currentData(),
            interface=self.iface.currentData(),
            channel=self.channel.text().strip(),
            bitrate=self.bitrate.currentData(),
            fd=self.fd.isChecked(),
            data_bitrate=self.data_bitrate.currentData(),
            read_only=self.read_only.isChecked(),
            log_path=self.log_path.text().strip(),
            replay_speed=self.speed.currentData(),
        )

    def _load_settings(self) -> None:
        s = self.settings
        self.kind.setCurrentIndex(int(s.value("conn/kind", 0)))
        idx = self.iface.findData(s.value("conn/interface", "pcan"))
        self.iface.setCurrentIndex(max(0, idx))
        self._on_iface()
        self.channel.setText(str(s.value("conn/channel", self.channel.text())))
        self.bitrate.setCurrentIndex(max(0, self.bitrate.findData(int(s.value("conn/bitrate", 500_000)))))
        self.read_only.setChecked(str(s.value("conn/read_only", "true")).lower() == "true")
        self.log_path.setText(str(s.value("conn/log_path", "")))

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("conn/kind", self.kind.currentIndex())
        s.setValue("conn/interface", self.iface.currentData())
        s.setValue("conn/channel", self.channel.text())
        s.setValue("conn/bitrate", self.bitrate.currentData())
        s.setValue("conn/read_only", "true" if self.read_only.isChecked() else "false")
        s.setValue("conn/log_path", self.log_path.text())


class TransmitPanel(QWidget):
    """Envío manual o periódico de una trama (útil para validar hipótesis en banco)."""

    sendRequested = Signal(object)  # CanFrame

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        self.arb_id = QLineEdit("123")
        self.arb_id.setMaximumWidth(110)
        self.arb_id.setPlaceholderText("ID hex")
        self.ext = QCheckBox("Ext")
        self.data = QLineEdit("00 00 00 00 00 00 00 00")
        self.data.setPlaceholderText("Datos hex, p. ej. 01 02 FF")
        self.period = QSpinBox()
        self.period.setRange(0, 60000)
        self.period.setSuffix(" ms")
        self.period.setSpecialValueText("una vez")
        self.period.setValue(0)
        self.btn = QPushButton("Enviar")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self._on_click)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        for w in (QLabel("ID"), self.arb_id, self.ext, QLabel("Datos"), self.data, QLabel("Periodo"), self.period, self.btn):
            lay.addWidget(w)
        lay.setStretchFactor(self.data, 1)
        lay.addWidget(self.status)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._send_once)

    def set_enabled(self, enabled: bool, reason: str = "") -> None:
        if not enabled:
            self.stop()
        self.btn.setEnabled(enabled)
        self.status.setText("" if enabled else reason)

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.btn.setText("Enviar")

    def _build(self) -> CanFrame | None:
        try:
            arb = int(self.arb_id.text().strip().lower().removeprefix("0x"), 16)
            limit = 0x1FFFFFFF if self.ext.isChecked() else 0x7FF
            if not 0 <= arb <= limit:
                raise ValueError(f"ID fuera de rango (máx. 0x{limit:X})")
            data = parse_hex_bytes(self.data.text())
        except ValueError as exc:
            self.status.setText(str(exc))
            return None
        import time

        return CanFrame(time.time(), arb, data, is_extended=self.ext.isChecked(), is_rx=False, is_fd=len(data) > 8)

    def _send_once(self) -> None:
        frame = self._build()
        if frame is None:
            self.stop()
            return
        self.sendRequested.emit(frame)

    def _on_click(self) -> None:
        if self._timer.isActive():
            self.stop()
            return
        if self.period.value() == 0:
            self._send_once()
        else:
            if self._build() is None:
                return
            self._timer.start(self.period.value())
            self.btn.setText("Detener")


class NewSignalDialog(QDialog):
    """Define una señal a partir de los bits arrastrados en el mapa (flujo de Cabana)."""

    def __init__(self, parent, msg_label: str, a: tuple[int, int], b: tuple[int, int], data: bytes):
        super().__init__(parent)
        from ..core.dbc import selection_to_signal

        self._to_signal = selection_to_signal
        self._a, self._b, self._data = a, b, data
        self.setWindowTitle(f"Nueva señal · {msg_label}")
        self.setMinimumWidth(380)
        form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name = QLineEdit(f"Signal_B{min(a[0], b[0])}")
        self.order = QComboBox()
        self.order.addItem("Intel (little endian)", "little_endian")
        self.order.addItem("Motorola (big endian)", "big_endian")
        # Si el arrastre va de un byte bajo a uno alto empezando por el MSB, sugerir Motorola.
        if a[0] != b[0] and (a[1] == 7 or b[1] == 7) and min(a, b)[1] == 7:
            self.order.setCurrentIndex(1)
        self.signed = QCheckBox("Con signo (complemento a 2)")
        self.scale = QLineEdit("1")
        self.offset = QLineEdit("0")
        self.unit = QLineEdit("")
        self.layout_info = QLabel("")
        self.layout_info.setObjectName("muted")
        self.preview = QLabel("")
        self.preview.setFont(mono_font(9))
        form.addRow("Nombre", self.name)
        form.addRow("Orden de bytes", self.order)
        form.addRow("", self.signed)
        form.addRow("Factor", self.scale)
        form.addRow("Offset", self.offset)
        form.addRow("Unidad", self.unit)
        form.addRow("Posición", self.layout_info)
        form.addRow("Valor actual", self.preview)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Crear")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        for w in (self.order, self.signed, self.scale, self.offset):
            sig = w.currentIndexChanged if isinstance(w, QComboBox) else (w.toggled if isinstance(w, QCheckBox) else w.textChanged)
            sig.connect(self._update)
        self._update()

    def values(self) -> dict:
        order = self.order.currentData()
        start, length = self._to_signal(self._a, self._b, order)
        return {
            "name": self.name.text().strip(),
            "start": start,
            "length": length,
            "byte_order": order,
            "is_signed": self.signed.isChecked(),
            "scale": float(self.scale.text().replace(",", ".")),
            "offset": float(self.offset.text().replace(",", ".")),
            "unit": self.unit.text().strip(),
        }

    def _update(self) -> None:
        from ..core.dbc import signal_bit_positions

        try:
            v = self.values()
        except ValueError:
            self.preview.setText("factor/offset no válidos")
            return
        cells = signal_bit_positions(v["start"], v["length"], v["byte_order"])
        self.layout_info.setText(f"bit de inicio {v['start']}, longitud {v['length']}  ({cells[0][0]}.{cells[0][1]} → {cells[-1][0]}.{cells[-1][1]})")
        # Valor crudo leyendo los bits en el orden de la señal (MSB primero en Motorola, LSB primero en Intel).
        raw = 0
        if v["byte_order"] == "little_endian":
            for i, (byte, bit) in enumerate(cells):
                if byte < len(self._data):
                    raw |= ((self._data[byte] >> bit) & 1) << i
        else:
            for byte, bit in cells:
                raw = (raw << 1) | (((self._data[byte] >> bit) & 1) if byte < len(self._data) else 0)
        if v["is_signed"] and raw & (1 << (v["length"] - 1)):
            raw -= 1 << v["length"]
        self.preview.setText(f"raw {raw}  →  {raw * v['scale'] + v['offset']:.6g} {v['unit']}")

    def _accept(self) -> None:
        try:
            v = self.values()
        except ValueError:
            QMessageBox.warning(self, "Valores no válidos", "Factor y offset deben ser números.")
            return
        if not v["name"].isidentifier():
            QMessageBox.warning(self, "Nombre no válido", "Usa solo letras, números y _ (sin empezar por número).")
            return
        self.accept()
