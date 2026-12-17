"""Guía paso a paso: resalta cada zona de la ventana y explica qué hacer en ella.

Se muestra sola la primera vez que se abre la aplicación y se puede volver a abrir desde
Ayuda › Guía paso a paso. El resto de la ventana se oscurece pero sigue siendo usable: el usuario
puede hacer lo que pide el paso, y la guía lo detecta y marca el paso como hecho.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.analysis import classify_bytes
from .theme import C

SETTINGS_KEY = "tour/done"


@dataclass
class TourStep:
    title: str
    text: str
    target: Callable[[], QWidget | None] | None = None  # zona a resaltar (None = centrado, sin foco)
    done: Callable[[], bool] | None = None  # condición que indica que el usuario ya lo hizo
    action_label: str = ""  # botón opcional «hazlo por mí»
    action: Callable[[], None] | None = None
    prepare: Callable[[], None] | None = None  # se ejecuta al entrar en el paso (cambiar pestaña…)


def tour_seen() -> bool:
    return QSettings().value(SETTINGS_KEY, False, type=bool)


def _visible(widget: QWidget | None) -> QWidget | None:
    return widget if widget is not None and widget.isVisible() else None


def build_steps(win) -> list[TourStep]:
    """Pasos del flujo de ingeniería inversa, ligados a los widgets reales de la ventana principal."""

    def tool(action) -> QWidget | None:
        return _visible(win.toolbar.widgetForAction(action))

    def has_frames() -> bool:
        return bool(win.store.messages)

    def select_first() -> None:
        if win.msg_proxy.rowCount():
            win.tabs.setCurrentIndex(0)
            win.msg_view.selectRow(0)

    def plot_a_byte() -> None:
        if win.selected_key is None:
            select_first()
        if win.selected_key is not None:
            stats = win.store.messages.get(win.selected_key)
            if not stats or not stats.dlc:
                return
            # El byte de señal (no contador ni checksum) que más cambia: es el que interesa enseñar.
            roles = classify_bytes(stats)
            candidates = [i for i, r in enumerate(roles) if r.tag == "SIG"] or list(range(stats.dlc))
            best = max(candidates, key=lambda i: stats.byte_change_count[i])
            win.plot.toggle_byte(win.selected_key, best)

    def show_messages() -> None:
        win.tabs.setCurrentIndex(0)

    return [
        TourStep(
            "Bienvenido a ReverseCAN Studio",
            "Esta guía te lleva por el flujo completo de ingeniería inversa en unos minutos: conectar, "
            "localizar qué ID cambia con una acción, aislar los bits y convertirlos en una señal.<br><br>"
            "Puedes hacer cada paso tú mismo (la guía lo detecta) o usar el botón que lo hace por ti. "
            "Vuelve a abrirla cuando quieras en <b>Ayuda › Guía paso a paso</b>.",
        ),
        TourStep(
            "Conectar al bus",
            "Pulsa <b>Conectar</b> (Ctrl+K) y elige tu adaptador: PCAN, Kvaser, Vector, CANable… La conexión "
            "es de <b>solo lectura</b> por defecto: no se envía nada al vehículo.<br><br>"
            "Sin hardware, usa el <b>Simulador</b> (el botón del chip) para practicar con un coche virtual.",
            target=lambda: tool(win.a_connect),
            done=lambda: win.source is not None,
            action_label="Usar el simulador",
            action=win.quick_simulator,
        ),
        TourStep(
            "La lista de mensajes",
            "Cada fila es un identificador CAN. Verás su longitud, los datos (los bytes que cambian se "
            "iluminan: azul si suben, naranja si bajan), el ciclo medio, mínimo y máximo, el jitter y la "
            "frecuencia.<br><br>Ordena por cualquier columna haciendo clic en su cabecera.",
            target=lambda: win.msg_view,
            done=has_frames,
            prepare=show_messages,
        ),
        TourStep(
            "Elegir un ID",
            "Haz clic en una fila para analizarla. A la derecha aparece su mapa de bits.<br><br>"
            "Truco: el filtro de arriba a la derecha acepta IDs (<code>c4, 1a0</code>), exclusiones "
            "(<code>-25</code>) o nombres del DBC.",
            target=lambda: win.msg_view,
            done=lambda: win.selected_key is not None,
            action_label="Seleccionar el primero",
            action=select_first,
            prepare=show_messages,
        ),
        TourStep(
            "Mapa de bits",
            "Cada celda es un bit; el color indica con qué frecuencia cambia (gris nunca, rojo siempre). "
            "A la derecha, por byte: valor, nº de cambios, valores distintos y el <b>rol</b> detectado:<br>"
            "<b>CNT</b> contador · <b>CHK</b> checksum · <b>CONST</b> constante · <b>FLAG</b> · <b>SIG</b> "
            "posible señal.<br><br>Los contadores y checksums cambian siempre: descártalos.",
            target=lambda: _visible(win.inspector.grid),
        ),
        TourStep(
            "Fijar la referencia",
            "Con el vehículo <b>en reposo</b>, pulsa <b>N</b> (o este botón). Todo lo que ya cambia en reposo "
            "queda marcado como ruido.<br><br>A partir de aquí solo se resaltan los bits que cambien "
            "<b>después</b>.",
            target=lambda: tool(win.a_ref),
            done=lambda: win.store.has_reference,
            action_label="Fijar referencia ahora",
            action=win.set_reference,
        ),
        TourStep(
            "Provocar una acción",
            "Ahora haz <b>una sola</b> cosa en el vehículo: pisar el freno, girar el volante, abrir una puerta.<br>"
            "<br>Los IDs con bits nuevos pasan a <b>azul y negrita</b> y el aviso superior los cuenta. "
            "<b>Ctrl+Shift+N</b> oculta todos los demás. En el mapa de bits, los bits nuevos aparecen "
            "<b>enmarcados</b>.",
            target=lambda: win.msg_view,
            prepare=show_messages,
        ),
        TourStep(
            "Graficar",
            "Haz clic en un byte del mapa de bits (B0…B7) para verlo en la gráfica. Si su curva sigue a tu "
            "acción (sube al frenar, por ejemplo), has encontrado la señal.",
            target=lambda: _visible(win.inspector.grid),
            done=lambda: bool(win.plot.series),
            action_label="Graficar el byte más activo",
            action=plot_a_byte,
        ),
        TourStep(
            "Medir",
            "Pasa el ratón por la gráfica para leer valores. Activa <b>Cursores Δ</b> y arrastra las dos "
            "líneas para medir tiempos y diferencias de valor entre dos instantes.",
            target=lambda: win.plot,
        ),
        TourStep(
            "Crear la señal",
            "<b>Arrastra</b> sobre los bits de la señal en el mapa de bits. Elige el orden de bytes (Intel o "
            "Motorola), signo, factor, offset y unidad; la vista previa muestra el valor resultante.<br><br>"
            "Las señales se guardan en un DBC con <b>Ctrl+S</b>.",
            target=lambda: _visible(win.inspector.grid),
        ),
        TourStep(
            "Atajo: asignar funciones",
            "Si sabes qué quieres encontrar, deja que la aplicación lo haga: <b>Análisis › Asignar "
            "funciones</b> (Ctrl+Shift+A). Elige «Freno», pulsa <b>Empezar</b>, pisa y suelta: detecta la "
            "señal que cambia, te avisa y la añade al DBC, como al configurar un mando.<br><br>"
            "Para casos más finos está el <b>Buscador de señales</b> (Ctrl+G).",
            target=lambda: win.menuBar(),
        ),
        TourStep(
            "Grabar y reutilizar",
            "<b>Grabar</b> (Ctrl+R) guarda la captura con sus metadatos (vehículo, comentario…) y puede "
            "parar sola por tiempo o nº de tramas. <b>Abrir log</b> la reproduce más tarde, y el "
            "<b>Streamer</b> (Ver › Streamer) la reinyecta en un banco de pruebas.",
            target=lambda: tool(win.a_record),
        ),
        TourStep(
            "Listo",
            "Ya conoces el flujo completo. Otros paneles útiles: <b>Estadísticas del bus</b> (Ctrl+B), "
            "<b>Transmitir</b> (Ctrl+T) y la pestaña <b>Traza</b> (Ctrl+2).<br><br>"
            "Esta guía sigue disponible en <b>Ayuda › Guía paso a paso</b>, y la referencia de atajos "
            "en <b>Ayuda › Guía rápida</b> (F1).",
            target=lambda: win.menuBar(),
        ),
    ]


class _Shade(QWidget):
    """Capa que oscurece la ventana dejando un hueco alrededor del objetivo. No intercepta el ratón."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hole = QRect()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRect(self.rect().toRectF())
        if not self.hole.isNull():
            inner = QPainterPath()
            inner.addRoundedRect(self.hole.toRectF(), 3, 3)
            path = path.subtracted(inner)
        p.fillPath(path, QColor(0, 0, 0, 120))
        if not self.hole.isNull():
            p.setPen(QPen(QColor(C.ACCENT), 2))
            p.drawRoundedRect(self.hole.toRectF(), 3, 3)


class GuidedTour(QObject):
    """Controla la secuencia de pasos, la capa de sombreado y la tarjeta explicativa."""

    PAD = 6
    CARD_W = 400

    def __init__(self, window: QWidget, steps: list[TourStep]):
        super().__init__(window)
        self.win = window
        self.steps = steps
        self.index = 0
        self.shade = _Shade(window)
        self.card = QFrame(window)
        self.card.setObjectName("tourCard")
        self._build_card()
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)
        self._esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), window, activated=self.finish)
        window.installEventFilter(self)

    # ------------------------------------------------------------------ UI
    def _build_card(self) -> None:
        self.card.setFixedWidth(self.CARD_W)
        self.counter = QLabel()
        self.counter.setObjectName("muted")
        self.title = QLabel()
        self.title.setObjectName("h1")
        self.title.setWordWrap(True)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.state = QLabel()
        self.btn_skip = QPushButton("Saltar guía")
        self.btn_skip.setFlat(True)
        self.btn_skip.clicked.connect(self.finish)
        self.btn_prev = QPushButton("Anterior")
        self.btn_prev.clicked.connect(lambda: self.go(self.index - 1))
        self.btn_action = QPushButton()
        self.btn_action.clicked.connect(self._do_action)
        self.btn_next = QPushButton("Siguiente")
        self.btn_next.setDefault(True)
        self.btn_next.clicked.connect(self._next)
        action_row = QHBoxLayout()
        action_row.addWidget(self.btn_action)
        action_row.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.btn_skip)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_prev)
        buttons.addWidget(self.btn_next)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        lay.addWidget(self.counter)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addWidget(self.state)
        lay.addLayout(action_row)
        lay.addLayout(buttons)
        lay.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        self.restyle()

    def restyle(self) -> None:
        self.card.setStyleSheet(
            f"QFrame#tourCard {{ background: {C.SURFACE}; border: 1px solid {C.ACCENT}; border-radius: 3px; }}"
            f"QFrame#tourCard QLabel {{ background: transparent; border: none; }}"
        )
        self.state.setStyleSheet(f"color: {C.OK};")
        self.shade.update()

    # --------------------------------------------------------------- control
    def start(self, index: int = 0) -> None:
        self.shade.setGeometry(self.win.rect())
        self.shade.show()
        self.shade.raise_()
        self.card.show()
        self.card.raise_()
        self._timer.start()
        self.go(index)

    def go(self, index: int) -> None:
        self.index = max(0, min(index, len(self.steps) - 1))
        step = self.steps[self.index]
        if step.prepare is not None:
            step.prepare()
        total = len(self.steps)
        self.counter.setText(f"Paso {self.index + 1} de {total}")
        self.title.setText(step.title)
        self.body.setText(step.text)
        self.btn_prev.setEnabled(self.index > 0)
        self.btn_next.setText("Terminar" if self.index == total - 1 else "Siguiente")
        self.btn_action.setText(step.action_label)
        self.btn_action.setVisible(bool(step.action))
        self._refresh()

    def finish(self) -> None:
        QSettings().setValue(SETTINGS_KEY, True)
        self._timer.stop()
        self.win.removeEventFilter(self)
        self._esc.setEnabled(False)
        self.shade.hide()
        self.card.hide()
        self.shade.deleteLater()
        self.card.deleteLater()
        self.deleteLater()
        if getattr(self.win, "tour", None) is self:
            self.win.tour = None

    def _next(self) -> None:
        if self.index >= len(self.steps) - 1:
            self.finish()
        else:
            self.go(self.index + 1)

    def _do_action(self) -> None:
        step = self.steps[self.index]
        if step.action is not None:
            step.action()
        QTimer.singleShot(150, self._refresh)

    # --------------------------------------------------------------- refresco
    def _refresh(self) -> None:
        step = self.steps[self.index]
        done = bool(step.done and step.done())
        self.state.setText("Hecho. Pulsa Siguiente para continuar." if done else "")
        self.state.setVisible(done)
        self.btn_action.setEnabled(not done)
        target = step.target() if step.target else None
        hole = QRect()
        if target is not None and target.isVisible():
            top_left = target.mapTo(self.win, target.rect().topLeft())
            hole = QRect(top_left, target.size()).adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD)
            hole = hole.intersected(self.win.rect().adjusted(2, 2, -2, -2))
        if hole != self.shade.hole:
            self.shade.hole = hole
            self.shade.update()
        self._place_card(hole)

    def _place_card(self, hole: QRect) -> None:
        area = self.win.rect().adjusted(12, 12, -12, -12)
        w = self.CARD_W
        h = self.card.layout().totalHeightForWidth(w)
        if hole.isNull():
            x, y = area.center().x() - w // 2, area.center().y() - h // 2
        else:
            gap = 12
            candidates = (
                (hole.left(), hole.bottom() + gap),  # debajo
                (hole.right() + gap, hole.top()),  # a la derecha
                (hole.left() - w - gap, hole.top()),  # a la izquierda
                (hole.left(), hole.top() - h - gap),  # encima
            )
            x, y = candidates[0]
            for cx, cy in candidates:
                # Se ajusta a la ventana y se acepta si cabe sin tapar el objetivo
                cx = max(area.left(), min(cx, area.right() - w))
                cy = max(area.top(), min(cy, area.bottom() - h))
                rect = QRect(cx, cy, w, h)
                if area.contains(rect) and not rect.intersects(hole):
                    x, y = cx, cy
                    break
            else:  # el objetivo ocupa casi toda la ventana: tarjeta dentro, en la esquina inferior derecha
                x, y = hole.right() - w - 16, hole.bottom() - h - 16
        x = max(area.left(), min(x, area.right() - w))
        y = max(area.top(), min(y, area.bottom() - h))
        self.card.setGeometry(x, y, w, h)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.win and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self.shade.setGeometry(self.win.rect())
            self._refresh()
        return False
