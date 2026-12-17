"""Panel del Streamer: reinyecta una grabación en el bus con su temporización original.

Referencia funcional: modo *CAN Streamer* del AiM CANKey (una pasada o en bucle, con retardo).
Solo se habilita con una conexión que admita transmisión y exige confirmación antes de empezar.
"""

from __future__ import annotations

import queue
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.frame import CanFrame
from ..core.sources import FrameSource, load_recording
from ..core.streamer import CanStreamer, StreamerConfig
from .dialogs import LOG_FILTER
from .theme import C

MODE_ONCE, MODE_REPEAT, MODE_LOOP = range(3)


class StreamerPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._frames: list[CanFrame] = []
        self._source: FrameSource | None = None
        self._streamer: CanStreamer | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._poll)

        self.path = QLineEdit()
        self.path.setPlaceholderText("Grabación a reinyectar (.asc, .blf, .log, .trc, .csv, CSV AiM, .xck/.xcz…)")
        self.path.setReadOnly(True)
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        file_row = QHBoxLayout()
        file_row.addWidget(self.path, 1)
        file_row.addWidget(browse)
        self.info = QLabel("Sin grabación cargada")
        self.info.setObjectName("muted")

        self.mode = QComboBox()
        self.mode.addItems(["Una vez", "Repetir", "En bucle"])
        self.reps = QSpinBox()
        self.reps.setRange(2, 100_000)
        self.reps.setValue(3)
        self.reps.setEnabled(False)
        self.mode.currentIndexChanged.connect(lambda i: self.reps.setEnabled(i == MODE_REPEAT))
        mode_row = QHBoxLayout()
        mode_row.addWidget(self.mode, 1)
        mode_row.addWidget(QLabel("veces"))
        mode_row.addWidget(self.reps)

        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 3600)
        self.delay.setDecimals(1)
        self.delay.setSuffix(" s")
        self.speed = QComboBox()
        for text, value in (("Tiempo real (1×)", 1.0), ("0,5×", 0.5), ("2×", 2.0), ("10×", 10.0),
                            ("Lo más rápido posible", 0.0)):
            self.speed.addItem(text, value)
        self.only_tx = QCheckBox("Enviar solo las tramas marcadas Tx en la grabación")

        self.btn_start = QPushButton("Iniciar")
        self.btn_start.clicked.connect(self._start)
        self.btn_pause = QPushButton("Pausa")
        self.btn_pause.setCheckable(True)
        self.btn_pause.toggled.connect(self._pause)
        self.btn_stop = QPushButton("Detener")
        self.btn_stop.clicked.connect(self.stop)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFormat("%v / %m")
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        for widget, width in ((self.mode, 150), (self.reps, 80), (self.delay, 90), (self.speed, 170)):
            widget.setFixedWidth(width)
        file_row.insertWidget(0, QLabel("Fichero"))
        opts = QHBoxLayout()
        for label, widget in (("Modo", self.mode), ("veces", self.reps), ("Retardo", self.delay),
                              ("Velocidad", self.speed)):
            opts.addWidget(QLabel(label))
            opts.addWidget(widget)
            opts.addSpacing(8)
        opts.addWidget(self.only_tx)
        opts.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.btn_start)
        buttons.addWidget(self.btn_pause)
        buttons.addWidget(self.btn_stop)
        buttons.addWidget(self.progress, 1)
        warn = QLabel("Solo en banco o con el vehículo inmovilizado: reinyectar tramas puede activar actuadores.")
        warn.setStyleSheet(f"color:{C.WARN}; background: transparent;")
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(warn)
        self.status.setWordWrap(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)
        lay.addLayout(file_row)
        lay.addWidget(self.info)
        lay.addLayout(opts)
        lay.addLayout(buttons)
        lay.addLayout(foot)
        self._enabled_reason = "Sin conexión"
        self._sync_buttons()

    # ------------------------------------------------------------------ API
    def set_source(self, source: FrameSource | None) -> None:
        """Fuente por la que se transmitirá. Se detiene el stream si cambia o deja de admitir TX."""
        if source is not self._source:
            self.stop()
        self._source = source
        if source is None:
            self._enabled_reason = "Sin conexión."
        elif not source.can_transmit:
            self._enabled_reason = "La conexión actual es de solo lectura: reconecta desactivando «Solo lectura»."
        else:
            self._enabled_reason = ""
        self._sync_buttons()

    def stop(self) -> None:
        streamer = self._streamer
        self._timer.stop()
        if streamer is not None:
            try:
                streamer.stop()
            except TimeoutError as exc:
                # Se conserva la referencia: no se puede iniciar otro stream mientras el hilo siga vivo.
                self.status.setText(f"El stream no se detuvo a tiempo: {exc}")
                self._timer.start()
                return
            self._streamer = None
            self._report_end(streamer, "Detenido")
        self.btn_pause.setChecked(False)
        self._sync_buttons()

    # ---------------------------------------------------------------- lógica
    def _browse(self) -> None:
        settings = QSettings()
        start = settings.value("streamer/last", "")
        path, _ = QFileDialog.getOpenFileName(self, "Grabación a reinyectar", start, LOG_FILTER)
        if not path:
            return
        settings.setValue("streamer/last", path)
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            frames, counters = load_recording(path)
        except Exception as exc:  # noqa: BLE001 - cualquier error de lectura se muestra
            QMessageBox.warning(self, "No se pudo leer", f"{Path(path).name}: {exc}")
            return
        finally:
            self.unsetCursor()
        self._frames = frames
        self.path.setText(path)
        if frames:
            duration = frames[-1].timestamp - frames[0].timestamp
            ids = len({f.key for f in frames})
            tx = sum(1 for f in frames if not f.is_rx)
            skipped = counters.error_frames + counters.remote_frames
            extra = f" · {skipped} de error/remotas descartadas" if skipped else ""
            if counters.truncated:
                extra += " · CORTADA: solo se han cargado las primeras tramas"
            self.info.setText(f"{len(frames):,} tramas · {ids} IDs · {duration:.2f} s · {tx:,} Tx{extra}".replace(",", "."))
        else:
            self.info.setText("La grabación no contiene tramas de datos")
        self._sync_buttons()

    def _config(self) -> StreamerConfig:
        mode = self.mode.currentIndex()
        return StreamerConfig(
            loop=mode == MODE_LOOP,
            repetitions=self.reps.value() if mode == MODE_REPEAT else 1,
            start_delay=self.delay.value(),
            speed=self.speed.currentData(),
            only_tx=self.only_tx.isChecked(),
        )

    def _start(self) -> None:
        if self._source is None or not self._source.can_transmit or not self._frames:
            return
        cfg = self._config()
        frames = [f for f in self._frames if not cfg.only_tx or not f.is_rx]
        if not frames:
            QMessageBox.information(self, "Streamer", "No hay tramas Tx en la grabación.")
            return
        mode = "en bucle" if cfg.loop else f"{cfg.repetitions} vez/veces"
        answer = QMessageBox.warning(
            self,
            "Confirmar inyección en el bus",
            f"Se van a transmitir {len(frames):,} tramas {mode} por\n{self._source.config.describe()}.\n\n"
            "Hazlo solo en un banco de pruebas o con el vehículo inmovilizado. ¿Continuar?".replace(",", "."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._streamer = CanStreamer.for_source(self._source, self._frames, cfg)
            self._streamer.start()
        except Exception as exc:  # noqa: BLE001 - PermissionError u otro error al arrancar
            self._streamer = None
            QMessageBox.critical(self, "Streamer", str(exc))
            return
        self.progress.setRange(0, len(frames))
        self.progress.setValue(0)
        self.status.setText("Transmitiendo…" if cfg.start_delay <= 0 else f"Esperando {cfg.start_delay:.1f} s…")
        self._timer.start()
        self._sync_buttons()

    def _pause(self, paused: bool) -> None:
        if self._streamer is None:
            return
        if paused:
            self._streamer.pause()
            self.status.setText("En pausa")
        else:
            self._streamer.resume()
            self.status.setText("Transmitiendo…")

    def _poll(self) -> None:
        streamer = self._streamer
        if streamer is None:
            return
        if not streamer.running and streamer.events.empty():
            # Hilo terminado tras un stop() que expiró: ya se puede liberar.
            self._streamer = None
            self._timer.stop()
            self._sync_buttons()
            return
        sent, total, pass_index, elapsed = streamer.progress
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(sent)
        if not streamer.paused and sent:
            self.status.setText(f"Pasada {pass_index + 1} · {elapsed:.1f} s")
        try:
            while True:
                kind, text = streamer.events.get_nowait()
                if kind == "error":
                    self._streamer = None
                    self._timer.stop()
                    self.status.setText(f"Error: {text}")
                    self._sync_buttons()
                    return
                if kind == "finished":
                    self._streamer = None
                    self._timer.stop()
                    self._report_end(streamer, text)
                    self._sync_buttons()
                    return
        except queue.Empty:
            pass

    def _report_end(self, streamer: CanStreamer, text: str) -> None:
        rep = streamer.timing_report()
        if rep.get("samples"):
            text += f" · retraso medio {rep['mean_ms']:.2f} ms, máx {rep['max_ms']:.2f} ms"
        self.status.setText(text)

    def _sync_buttons(self) -> None:
        active = self._streamer is not None
        can_start = not active and not self._enabled_reason and bool(self._frames)
        self.btn_start.setEnabled(can_start)
        self.btn_pause.setEnabled(active)
        self.btn_stop.setEnabled(active)
        if not active and self._enabled_reason:
            self.status.setText(self._enabled_reason)
