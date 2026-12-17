"""Modo aprendizaje: «acciona la función y la detecto», como al configurar los botones de un mando.

Flujo de una sesión:

1. **Reposo** (``BASELINE``): durante unos segundos no se toca nada; ese intervalo es el estado A.
2. **Espera de la acción** (``WAITING``): el usuario acciona la función (pisa el freno, pone el
   intermitente…). Se compara continuamente el reposo con una ventana deslizante reciente (estado B)
   usando :func:`reversecan.core.finder.compare_states`.
3. **Detectado** (``DETECTED``): cuando la mejor candidata supera el umbral en varias comprobaciones
   seguidas (para no saltar con un pico), se avisa. El usuario la asigna o la descarta; al descartarla
   se sigue escuchando ignorando esa candidata.

No depende de Qt: la interfaz solo llama a :meth:`LearnSession.update` con un temporizador.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from .finder import Candidate, _arrays, compare_states
from .frame import MessageKey
from .store import MessageStore

# Funciones típicas de un vehículo, en el orden en que suele ser cómodo probarlas.
PRESET_FUNCTIONS = (
    "Freno",
    "Acelerador",
    "Volante",
    "Intermitente izquierdo",
    "Intermitente derecho",
    "Luces de cruce",
    "Puerta conductor",
    "Marcha atrás",
    "Freno de mano",
    "Claxon",
)


class LearnPhase(str, Enum):
    IDLE = "idle"
    BASELINE = "baseline"  # reposo: no tocar nada
    WAITING = "waiting"  # esperando la acción
    PRESSED = "pressed"  # cambio visto: esperando a que se suelte para confirmar
    DETECTED = "detected"  # confirmado (o sin confirmar si se agotó la espera)


@dataclass
class LearnConfig:
    baseline_s: float = 2.0  # duración del reposo (estado A)
    window_s: float = 0.8  # ventana deslizante de la acción (estado B)
    threshold: float = 0.85  # puntuación mínima de la candidata
    confirmations: int = 2  # comprobaciones seguidas con la misma candidata
    timeout_s: float = 30.0  # sin detección en este tiempo → se avisa (sin cancelar)
    preroll_s: float = 4.0  # historia previa al reposo que también cuenta como «reposo»
    require_release: bool = True  # confirmar viendo que la candidata vuelve a su valor de reposo
    release_window_s: float = 0.4  # ventana para comprobar que ya se soltó
    release_timeout_s: float = 30.0  # sin soltar en este tiempo → se propone sin confirmar


def _identity(c: Candidate) -> tuple:
    return (c.key, c.kind, c.byte_index, c.bit)


@dataclass
class LearnSession:
    store: MessageStore
    function: str
    config: LearnConfig = field(default_factory=LearnConfig)
    phase: LearnPhase = LearnPhase.IDLE
    candidate: Candidate | None = None
    alternatives: list[Candidate] = field(default_factory=list)
    pressed: list[Candidate] = field(default_factory=list)  # candidatas vistas al accionar
    confirmed: bool = False  # True si la candidata volvió al reposo al soltar
    baseline: tuple[float, float] | None = None
    rest: dict = field(default_factory=dict)  # key -> matriz uint8 de las tramas en reposo
    _started: float = 0.0
    _waiting_since: float = 0.0
    _pressed_since: float = 0.0
    _last_top: tuple | None = None
    _hits: int = 0
    _rejected: set = field(default_factory=set)
    _recent_cache: dict | None = None

    # ------------------------------------------------------------- control
    def start(self, now: float) -> None:
        """Empieza el reposo en el instante de bus ``now``."""
        self.phase = LearnPhase.BASELINE
        self._started = now
        self.baseline = None
        self.candidate = None
        self.alternatives = []
        self.pressed = []
        self.confirmed = False
        self._rejected.clear()
        self._reset_hits()

    def reject(self) -> None:
        """La candidata no era la función: se descarta y se sigue escuchando."""
        if self.candidate is not None:
            self._rejected.add(_identity(self.candidate))
        self.candidate = None
        self.alternatives = []
        self.pressed = []
        self.confirmed = False
        self.phase = LearnPhase.WAITING
        self._reset_hits()

    def accept_alternative(self, index: int) -> None:
        """Sustituye la candidata por una de las alternativas mostradas."""
        if 0 <= index < len(self.alternatives):
            self.candidate = self.alternatives[index]

    def baseline_progress(self, now: float) -> float:
        if self.phase is not LearnPhase.BASELINE:
            return 1.0
        return max(0.0, min(1.0, (now - self._started) / self.config.baseline_s))

    def waiting_for(self, now: float) -> float:
        return now - self._waiting_since if self.phase is LearnPhase.WAITING else 0.0

    def timed_out(self, now: float) -> bool:
        return self.phase is LearnPhase.WAITING and self.waiting_for(now) > self.config.timeout_s

    # ------------------------------------------------------------ ciclo
    def update(self, now: float) -> LearnPhase:
        """Avanza la máquina de estados. Devuelve la fase tras la actualización."""
        cfg = self.config
        self._recent_cache = {}
        if self.phase is LearnPhase.BASELINE and now - self._started >= cfg.baseline_s:
            self.baseline = (self._started, now)
            self.rest = rest_snapshot(self.store, self._started - cfg.preroll_s, now)
            self.phase = LearnPhase.WAITING
            self._waiting_since = now
            self._reset_hits()
        elif self.phase is LearnPhase.WAITING and self.baseline is not None:
            self._wait_for_action(now)
        elif self.phase is LearnPhase.PRESSED:
            self._wait_for_release(now)
        return self.phase

    def _candidates(self, start: float, now: float) -> list[Candidate]:
        assert self.baseline is not None
        return [
            c for c in compare_states(self.store, self.baseline, (start, now), limit=20)
            if c.score >= self.config.threshold * 0.6
            and _identity(c) not in self._rejected
            and is_novel(c, self.rest, self._recent(c.key, start, now))
        ]

    def _wait_for_action(self, now: float) -> None:
        cfg = self.config
        start = max(self._waiting_since, now - cfg.window_s)
        if now - start < cfg.window_s * 0.5:
            return  # aún no hay suficiente acción acumulada
        candidates = self._candidates(start, now)
        top = candidates[0] if candidates and candidates[0].score >= cfg.threshold else None
        if top is None:
            self._reset_hits()
            return
        ident = _identity(top)
        self._hits = self._hits + 1 if ident == self._last_top else 1
        self._last_top = ident
        if self._hits < cfg.confirmations:
            return
        strong = [c for c in candidates if c.score >= cfg.threshold]
        if not cfg.require_release:
            self._detect(strong[0], strong[1:] + [c for c in candidates if c not in strong], confirmed=False)
            return
        self.pressed = strong[:8]
        self._pressed_since = now
        self.phase = LearnPhase.PRESSED

    def _wait_for_release(self, now: float) -> None:
        cfg = self.config
        start = now - cfg.release_window_s
        released = [c for c in self.pressed if self._back_to_rest(c, self._recent(c.key, start, now))]
        if released:
            # De las que volvieron al reposo, la que se mantuvo firme durante toda la pulsación (un pedal,
            # un interruptor) gana a los bits de una magnitud que oscila mientras se acciona.
            held = self._recent_hold(self._pressed_since, start)
            released.sort(key=lambda c: (held(c), c.score), reverse=True)
            others = [c for c in self.pressed if c not in released]
            self._detect(released[0], released[1:] + others, confirmed=True)
        elif now - self._pressed_since > cfg.release_timeout_s:
            self._detect(self.pressed[0], self.pressed[1:], confirmed=False)
        else:  # mientras sigue accionada pueden aparecer más candidatas (p. ej. un segundo bit)
            win = max(self._pressed_since - cfg.window_s, now - cfg.window_s)
            for c in self._candidates(win, now):
                if c.score >= cfg.threshold and _identity(c) not in {_identity(p) for p in self.pressed}:
                    self.pressed.append(c)

    def _back_to_rest(self, c: Candidate, recent: np.ndarray | None) -> bool:
        rest = self.rest.get(c.key)
        if recent is None or recent.shape[0] < 2:
            return False
        if c.kind == "id":
            return False  # un ID que aparece no «vuelve»: se confirma por tiempo
        if rest is None or rest.shape[0] == 0:
            return False
        width = 2 if c.kind in ("u16le", "u16be") else 1
        if c.byte_index + width > min(rest.shape[1], recent.shape[1]):
            return False
        if c.kind == "bit" and c.bit is not None:
            # El byte entero debe volver a valores de reposo: un bit de una presión que oscila puede
            # pasar por 0 un instante sin que se haya soltado nada.
            rest_values = set(np.unique(rest[:, c.byte_index]).tolist())
            return all(int(v) in rest_values for v in np.unique(recent[:, c.byte_index]))
        r = _field_values(rest, c.kind, c.byte_index)
        v = _field_values(recent, c.kind, c.byte_index)
        lo, hi = r.min(), r.max()
        margin = max(1.0, 0.10 * (hi - lo))
        return bool(lo - margin <= v.mean() <= hi + margin)

    def _recent_hold(self, start: float, end: float):
        """Fracción del tiempo de pulsación en que cada candidata mantuvo su valor «accionado»."""

        def held(c: Candidate) -> float:
            data = self._recent(c.key, start, end)
            if data is None or data.shape[0] == 0 or c.kind == "id":
                return 0.0
            if c.kind == "bit" and c.bit is not None:
                if c.byte_index >= data.shape[1]:
                    return 0.0
                bits = (data[:, c.byte_index] >> c.bit) & 1
                return float(np.mean(bits == round(c.mean_b)))
            return 0.5  # magnitud analógica: neutra frente a un interruptor estable

        return held

    def _detect(self, cand: Candidate, alternatives: list[Candidate], confirmed: bool) -> None:
        self.candidate = cand
        self.alternatives = alternatives[:5]
        self.confirmed = confirmed
        self.phase = LearnPhase.DETECTED

    def _recent(self, key: MessageKey, start: float, end: float) -> np.ndarray | None:
        cache = self._recent_cache
        ck = (key, start, end)
        if cache is not None and ck in cache:
            return cache[ck]
        stats = self.store.messages.get(key)
        if stats is None:
            return None
        ts, data = _arrays(stats)
        out = data[(ts >= start) & (ts <= end)]
        if cache is not None:
            cache[ck] = out
        return out

    def _reset_hits(self) -> None:
        self._last_top = None
        self._hits = 0


def rest_snapshot(store: MessageStore, start: float, end: float) -> dict:
    """Tramas de cada ID en el intervalo de reposo (incluye unos segundos previos al reposo)."""
    out: dict = {}
    for key, stats in store.messages.items():
        ts, data = _arrays(stats)
        if ts.size:
            out[key] = data[(ts >= start) & (ts <= end)]
    return out


def _signed(values: np.ndarray, bits: int) -> np.ndarray:
    half = 1 << (bits - 1)
    return np.where(values >= half, values - (1 << bits), values)


def _field_values(data: np.ndarray, kind: str, i: int) -> np.ndarray:
    d = data.astype(np.int64)
    if kind == "byte":
        return d[:, i]
    if kind == "u16le":
        return d[:, i] | (d[:, i + 1] << 8)
    return (d[:, i] << 8) | d[:, i + 1]  # u16be


def _drifting_word(rest: np.ndarray, recent: np.ndarray, i: int) -> bool:
    """¿El byte ``i`` forma parte de un valor de 16 bits que ya variaba en reposo y solo se ha desplazado?

    Ejemplo: RPM de 0x0BF0 a 0x0C05 hace cambiar un bit del byte alto sin que nadie toque nada.
    """
    width = rest.shape[1]
    for j in (i - 1, i):
        if j < 0 or j + 1 >= width or j + 1 >= recent.shape[1]:
            continue
        for kind in ("u16le", "u16be"):
            r_u, v_u = _field_values(rest, kind, j), _field_values(recent, kind, j)
            if np.unique(r_u).size <= 32 or not v_u.size:  # en reposo apenas variaba: no es analógica
                continue
            for r, v in ((r_u, v_u), (_signed(r_u, 16), _signed(v_u, 16))):
                lo, hi = int(r.min()), int(r.max())
                margin = max(64, (hi - lo) // 4)
                if lo - margin <= v.min() and v.max() <= hi + margin:
                    return True
    return False


def is_novel(c: Candidate, rest: dict, recent: np.ndarray | None = None) -> bool:
    """Una acción produce valores que no aparecen en reposo; si ya se vieron, es ruido o deriva.

    Descarta los intermitentes y estados que parpadean solos (el bit toma ambos valores en reposo) y la
    deriva lenta de señales analógicas (RPM, temperaturas) que cruzan un bit alto sin intervención.
    """
    data = rest.get(c.key)
    if c.kind == "id":
        return data is None or data.shape[0] == 0
    if data is None or data.shape[0] == 0:
        return True
    width = 2 if c.kind in ("u16le", "u16be") else 1
    if c.byte_index + width > data.shape[1]:
        return True
    if c.kind == "bit" and c.bit is not None:
        bit_values = (data[:, c.byte_index] >> c.bit) & 1
        if np.any(bit_values == round(c.mean_b)):
            return False
        return recent is None or recent.shape[0] == 0 or not _drifting_word(data, recent, c.byte_index)
    values = _field_values(data, c.kind, c.byte_index)
    bits = 8 if c.kind == "byte" else 16
    lo, hi = values.min(), values.max()
    margin = max(1.0, 0.10 * (hi - lo))
    novel_unsigned = c.mean_b < lo - margin or c.mean_b > hi + margin
    if not novel_unsigned or recent is None or recent.shape[0] == 0 or c.byte_index + width > recent.shape[1]:
        return novel_unsigned
    if c.kind == "byte" and _drifting_word(data, recent, c.byte_index):
        return False  # byte alto/bajo de un valor de 16 bits que ya se movía en reposo
    # Con signo: un valor pequeño que cruza el cero (0x0002 → 0xFFFE) no es un salto, es deriva.
    rs = _signed(values, bits)
    vs = _signed(_field_values(recent, c.kind, c.byte_index), bits)
    lo_s, hi_s = rs.min(), rs.max()
    margin_s = max(2.0, 0.10 * (hi_s - lo_s))
    return bool(vs.mean() < lo_s - margin_s or vs.mean() > hi_s + margin_s)


# ------------------------------------------------------------------ asignación
def signal_name(function: str) -> str:
    """«Intermitente izq.» → ``Intermitente_izq``: identificador válido para el DBC."""
    text = unicodedata.normalize("NFKD", function).encode("ascii", "ignore").decode()
    text = re.sub(r"[^0-9A-Za-z]+", "_", text).strip("_")
    if not text:
        text = "Senal"
    if text[0].isdigit():
        text = "S_" + text
    return text


def signal_spec(candidate: Candidate) -> dict | None:
    """Parámetros de señal DBC (start, length, byte_order) para una candidata, o None si es un ID nuevo.

    Numeración de bits DBC: Intel (little_endian) empieza en el LSB; Motorola (big_endian) en el MSB.
    """
    i = candidate.byte_index
    if candidate.kind == "bit" and candidate.bit is not None:
        return {"start": i * 8 + candidate.bit, "length": 1, "byte_order": "little_endian"}
    if candidate.kind == "byte":
        return {"start": i * 8, "length": 8, "byte_order": "little_endian"}
    if candidate.kind == "u16le":
        return {"start": i * 8, "length": 16, "byte_order": "little_endian"}
    if candidate.kind == "u16be":
        return {"start": i * 8 + 7, "length": 16, "byte_order": "big_endian"}
    return None


def describe(candidate: Candidate) -> str:
    """Texto corto para el aviso: «2C1h · B1 bit 4 (0 → 1)»."""
    from .frame import format_id

    ident = f"{format_id(*candidate.key)}h"
    if candidate.kind == "id":
        return f"{ident} · aparece al accionar la función"
    if candidate.kind == "bit":
        return f"{ident} · B{candidate.byte_index} bit {candidate.bit} ({candidate.mean_a:.0f} → {candidate.mean_b:.0f})"
    width = {"byte": "byte", "u16le": "16 bit LE", "u16be": "16 bit BE"}.get(candidate.kind, candidate.kind)
    return f"{ident} · B{candidate.byte_index} {width} (media {candidate.mean_a:.4g} → {candidate.mean_b:.4g})"


@dataclass
class Assignment:
    function: str
    key: MessageKey
    description: str
    signal: str = ""  # nombre de la señal creada (vacío si solo se anotó el ID)
