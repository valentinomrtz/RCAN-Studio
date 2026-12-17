"""Asistente «Asignar funciones»: elige una función, acciónala y la aplicación detecta la señal.

Funciona como la configuración de un mando: reposo → «acciona el freno» → «suéltalo» → aviso con la
señal detectada → Asignar (crea la señal en el DBC, anota el ID y la grafica) → siguiente función.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..core.finder import Candidate
from ..core.learn import PRESET_FUNCTIONS, LearnPhase, LearnSession, describe
from ..core.store import MessageStore
from .theme import C

ROLE_ASSIGNED = Qt.ItemDataRole.UserRole + 1


class LearnDialog(QDialog):
    """Ventana no modal: el usuario puede seguir viendo la lista y la gráfica mientras acciona."""

    # (función, candidata) → la ventana principal crea la señal; devuelve el resultado con mark_assigned()
    assignRequested = Signal(str, object)

    def __init__(self, store: MessageStore, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Asignar funciones")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.resize(760, 420)
        self.store = store
        self.session: LearnSession | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self._busy_ms = 0.0
        self._options: list[Candidate] = []  # candidata detectada + alternativas, en el orden del desplegable

        # ---- lista de funciones
        self.functions = QListWidget()
        self.functions.setMinimumWidth(240)
        saved = QSettings().value("learn/functions", []) or []
        for name in saved or PRESET_FUNCTIONS:
            self._add_function(name)
        self.functions.setCurrentRow(0)
        self.functions.currentItemChanged.connect(lambda *_: self._select_function())
        btn_add = QPushButton("Añadir…")
        btn_add.clicked.connect(self._new_function)
        btn_del = QPushButton("Quitar")
        btn_del.clicked.connect(self._remove_function)
        left_buttons = QHBoxLayout()
        left_buttons.addWidget(btn_add)
        left_buttons.addWidget(btn_del)
        left_buttons.addStretch(1)
        left = QVBoxLayout()
        left.addWidget(QLabel("Funciones"))
        left.addWidget(self.functions, 1)
        left.addLayout(left_buttons)

        # ---- panel de la función actual
        self.title = QLabel()
        self.title.setObjectName("h1")
        self.instruction = QLabel()
        self.instruction.setWordWrap(True)
        self.instruction.setMinimumHeight(64)
        self.instruction.setTextFormat(Qt.TextFormat.RichText)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.result = QFrame()
        self.result.setObjectName("learnResult")
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        self.alternatives = QComboBox()
        self.alternatives.currentIndexChanged.connect(self._choose_alternative)
        rl = QVBoxLayout(self.result)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.addWidget(self.result_label)
        alt_row = QHBoxLayout()
        alt_row.addWidget(QLabel("Señal"))
        alt_row.addWidget(self.alternatives, 1)
        rl.addLayout(alt_row)
        self.result.hide()

        self.btn_start = QPushButton("Empezar")
        self.btn_start.setDefault(True)
        self.btn_start.clicked.connect(self.start)
        self.btn_assign = QPushButton("Asignar")
        self.btn_assign.clicked.connect(self._assign)
        self.btn_reject = QPushButton("No es esta")
        self.btn_reject.setToolTip("Descarta esta candidata y sigue escuchando")
        self.btn_reject.clicked.connect(self._reject)
        self.btn_cancel = QPushButton("Detener")
        self.btn_cancel.clicked.connect(self.stop)
        self.auto_next = QCheckBox("Pasar a la siguiente función al asignar")
        self.auto_next.setChecked(True)
        buttons = QHBoxLayout()
        for b in (self.btn_start, self.btn_assign, self.btn_reject, self.btn_cancel):
            buttons.addWidget(b)
        buttons.addStretch(1)
        hint = QLabel(
            "Consejo: deja el vehículo quieto al empezar. Acciona la función de forma clara durante un segundo "
            "y luego suéltala: la confirmación al soltar descarta derivas como la temperatura o las RPM."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        right = QVBoxLayout()
        right.addWidget(self.title)
        right.addWidget(self.instruction)
        right.addWidget(self.progress)
        right.addWidget(self.result)
        right.addStretch(1)
        right.addLayout(buttons)
        right.addWidget(self.auto_next)
        right.addWidget(hint)

        root = QHBoxLayout(self)
        root.addLayout(left)
        root.addSpacing(12)
        root.addLayout(right, 1)
        self.restyle()
        self._select_function()

    # ------------------------------------------------------------------ estilo
    def restyle(self) -> None:
        self.result.setStyleSheet(
            f"QFrame#learnResult {{ background: {C.ACCENT_SOFT}; border: 1px solid {C.ACCENT}; border-radius: 3px; }}"
            "QFrame#learnResult QLabel { background: transparent; }"
        )
        self.instruction.setStyleSheet("font-size: 11pt;")
        for i in range(self.functions.count()):
            item = self.functions.item(i)
            self._set_assigned(item, item.data(ROLE_ASSIGNED) or "")

    # ------------------------------------------------------------------ funciones
    def _add_function(self, name: str, assigned: str = "") -> QListWidgetItem:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, name)
        self.functions.addItem(item)
        self._set_assigned(item, assigned)
        return item

    def _set_assigned(self, item: QListWidgetItem, assigned: str) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        item.setData(ROLE_ASSIGNED, assigned)
        item.setText(f"{name}    —    {assigned}" if assigned else name)
        item.setForeground(QColor(C.OK) if assigned else self.palette().text().color())

    def _new_function(self) -> None:
        name, ok = QInputDialog.getText(self, "Nueva función", "Nombre (p. ej. «Limpiaparabrisas»):")
        if ok and name.strip():
            item = self._add_function(name.strip())
            self.functions.setCurrentItem(item)
            self._save_functions()

    def _remove_function(self) -> None:
        row = self.functions.currentRow()
        if row >= 0:
            self.functions.takeItem(row)
            self._save_functions()

    def _save_functions(self) -> None:
        names = [self.functions.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.functions.count())]
        QSettings().setValue("learn/functions", names)

    def current_function(self) -> str:
        item = self.functions.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def _select_function(self) -> None:
        self.stop()
        name = self.current_function()
        self.title.setText(name or "Sin función")
        self.instruction.setText("Pulsa <b>Empezar</b> con el vehículo en reposo." if name else
                                 "Añade una función a la lista.")

    # ------------------------------------------------------------------ ciclo
    def start(self) -> None:
        name = self.current_function()
        if not name:
            return
        if self.store.t0 is None:
            self.instruction.setText("No llegan datos: conecta el adaptador (o el simulador) antes de empezar.")
            return
        self.session = LearnSession(self.store, name)
        self.session.start(self.store.latest_ts)
        self.result.hide()
        self._timer.start()
        self._sync()

    def stop(self) -> None:
        self._timer.stop()
        self.session = None
        self.result.hide()
        self.progress.setValue(0)
        self._sync()

    def _tick(self) -> None:
        s = self.session
        if s is None:
            return
        # En buses muy cargados el análisis puede tardar: se espacia el ritmo para no congelar la interfaz.
        if self._busy_ms > 150:
            self._busy_ms -= 200
            return
        before = s.phase
        t = time.perf_counter()
        s.update(self.store.latest_ts)
        self._busy_ms = (time.perf_counter() - t) * 1000
        if s.phase is LearnPhase.DETECTED and before is not LearnPhase.DETECTED:
            self._timer.stop()
            self._on_detected()
        self._sync()

    def _on_detected(self) -> None:
        s = self.session
        assert s is not None and s.candidate is not None
        QApplication.beep()
        QApplication.alert(self, 1500)
        self.raise_()
        self.alternatives.blockSignals(True)
        self.alternatives.clear()
        self._options = [s.candidate, *s.alternatives]
        for option in self._options:
            self.alternatives.addItem(describe(option))
        self.alternatives.setCurrentIndex(0)
        self.alternatives.blockSignals(False)
        self._show_candidate(s.candidate)
        self.result.show()

    def _show_candidate(self, c: Candidate) -> None:
        s = self.session
        tag = "confirmado al soltar" if s and s.confirmed else "sin confirmar (no se soltó a tiempo)"
        self.result_label.setText(
            f"<b>{s.function if s else ''}</b> detectado en<br><span style='font-size:13pt'><b>{describe(c)}</b></span>"
            f"<br><span style='color:{C.MUTED}'>{tag} · puntuación {c.score:.2f}</span>"
        )

    def _choose_alternative(self, index: int) -> None:
        s = self.session
        if s is None or s.phase is not LearnPhase.DETECTED or not 0 <= index < len(self._options):
            return
        s.candidate = self._options[index]
        self._show_candidate(s.candidate)

    def _reject(self) -> None:
        if self.session is None:
            return
        self.session.reject()
        self.result.hide()
        self._timer.start()
        self._sync()

    def _assign(self) -> None:
        s = self.session
        if s is None or s.candidate is None:
            return
        self.assignRequested.emit(s.function, s.candidate)

    def mark_assigned(self, function: str, text: str) -> None:
        """La ventana principal confirma la asignación: se marca y se pasa a la siguiente pendiente."""
        for i in range(self.functions.count()):
            item = self.functions.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == function:
                self._set_assigned(item, text)
        self.stop()
        if self.auto_next.isChecked():
            for i in range(self.functions.count()):
                item = self.functions.item(i)
                if not item.data(ROLE_ASSIGNED):
                    self.functions.setCurrentItem(item)
                    break
        self.instruction.setText(
            f"<b>{function}</b> asignado a {text}. Elige la siguiente función y pulsa <b>Empezar</b>."
        )

    def _sync(self) -> None:
        s = self.session
        phase = s.phase if s else LearnPhase.IDLE
        now = self.store.latest_ts
        self.btn_start.setEnabled(phase in (LearnPhase.IDLE, LearnPhase.DETECTED))
        self.btn_start.setText("Repetir" if phase is LearnPhase.DETECTED else "Empezar")
        self.btn_assign.setEnabled(phase is LearnPhase.DETECTED)
        self.btn_reject.setEnabled(phase is LearnPhase.DETECTED)
        self.btn_cancel.setEnabled(phase not in (LearnPhase.IDLE,))
        self.functions.setEnabled(phase in (LearnPhase.IDLE, LearnPhase.DETECTED))
        if s is None:
            return
        name = f"<b>{s.function}</b>"
        if phase is LearnPhase.BASELINE:
            self.progress.setValue(int(s.baseline_progress(now) * 100))
            self.instruction.setText("Midiendo el reposo… <b>no toques nada</b>.")
        elif phase is LearnPhase.WAITING:
            self.progress.setValue(100)
            extra = ""
            if s.timed_out(now):
                extra = (f"<br><span style='color:{C.WARN}'>No se detecta nada. Acciónala con más claridad, "
                         "o puede que esa función no viaje por este bus.</span>")
            self.instruction.setText(f"Ahora acciona: {name} y mantenlo un segundo.{extra}")
        elif phase is LearnPhase.PRESSED:
            self.instruction.setText(
                f"Cambio detectado ({len(s.pressed)} candidata(s)). Ahora <b>suelta</b> {name} "
                "para confirmar."
            )
        elif phase is LearnPhase.DETECTED:
            self.instruction.setText("Revisa la detección y pulsa <b>Asignar</b>, o <b>No es esta</b> para seguir.")

    def closeEvent(self, event) -> None:  # noqa: N802 - API de Qt
        self.stop()
        super().closeEvent(event)
