"""Mapa de ECUs: qué IDs envía cada unidad, por la deriva de su reloj (fase 6).

Idea de CIDS (Cho y Shin, USENIX Security 2016) y CANvas (Kulandaivel et al., USENIX Security 2019):
cada ECU temporiza sus mensajes periódicos con su propio oscilador, que se desvía unas decenas o
cientos de ppm del nominal. Todos los IDs que envía una misma ECU comparten esa deriva, así que sus
periodos reales guardan una proporción racional exacta (1:1, 2:1, 5:1…) hasta la ppm; los de ECUs
distintas, no.

1. Para cada ID periódico se ajusta ``t_k = a + P·k`` por mínimos cuadrados sobre toda la captura
   (:class:`PeriodAccumulator`, O(1) en memoria, troceado en las pausas). No hace falta un reloj
   preciso: con miles de tramas, el ruido de las marcas de tiempo se promedia.
2. Dos IDs comparten reloj si ``P_i / P_j`` está a pocas ppm de una fracción sencilla (``p/q``, q ≤ 4).
3. Agrupación jerárquica con enlace completo sobre esa relación.

Sin dependencias de Qt.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

MIN_FRAMES = 500  # tramas mínimas para estimar el periodo con precisión de ppm
GAP_FACTOR = 5.0  # una separación > 5 periodos abre un tramo nuevo (pausa, bus parado)
MAX_DENOMINATOR = 4  # proporciones p/q con q ≤ 4 (1:1, 2:1, 10:3…); más, y una fracción encaja por azar
TOLERANCE_PPM = 3.0  # margen fijo, además del error estimado de cada periodo (barrido en bench/ecu_map.py)
MAX_SE_PPM = 5.0  # periodos menos precisos no se usan para agrupar
MAX_CV = 0.6  # IDs con un ciclo más irregular que esto no son periódicos (eventos)


class PeriodAccumulator:
    """Regresión t = a + P·k acumulada trama a trama, con un tramo nuevo tras cada pausa.

    La pendiente se combina entre tramos (cada uno con su ordenada): Σ Sxy / Σ Sxx.
    """

    __slots__ = ("_k", "_last", "_mk", "_mt", "_n", "_sxx", "_sxy", "_syy", "n", "sxx", "sxy", "syy", "dt_ema",
                 "segments")

    def __init__(self) -> None:
        self.n = 0
        self.sxx = self.sxy = self.syy = 0.0  # tramos cerrados
        self.segments = 0
        self.dt_ema = 0.0
        self._last: float | None = None
        self._reset_segment()

    def _reset_segment(self) -> None:
        self._n = 0
        self._k = 0
        self._mk = self._mt = 0.0
        self._sxx = self._sxy = self._syy = 0.0

    def _close_segment(self) -> None:
        if self._n >= 3:
            self.sxx += self._sxx
            self.sxy += self._sxy
            self.syy += self._syy
            self.segments += 1
        self._reset_segment()

    def update(self, t: float) -> None:
        if self._last is not None:
            dt = t - self._last
            if dt < 0:
                return
            if self.dt_ema > 0 and dt > GAP_FACTOR * self.dt_ema and dt > 0.05:
                self._close_segment()
            elif dt > 0:
                self.dt_ema = dt if self.dt_ema == 0 else 0.99 * self.dt_ema + 0.01 * dt
        self._last = t
        # Welford bivariante sobre (k, t) del tramo actual; k = índice de la trama dentro del tramo.
        k = float(self._k)
        self._k += 1
        self._n += 1
        self.n += 1
        dk = k - self._mk
        dt_ = t - self._mt
        self._mk += dk / self._n
        self._mt += dt_ / self._n
        self._sxx += dk * (k - self._mk)
        self._sxy += dk * (t - self._mt)
        self._syy += dt_ * (t - self._mt)

    def _totals(self) -> tuple[float, float, float]:
        extra = self._n >= 3
        return (self.sxx + (self._sxx if extra else 0.0), self.sxy + (self._sxy if extra else 0.0),
                self.syy + (self._syy if extra else 0.0))

    @property
    def period(self) -> float:
        sxx, sxy, _ = self._totals()
        return sxy / sxx if sxx > 0 else 0.0

    @property
    def period_se(self) -> float:
        """Error típico de la pendiente (s)."""
        sxx, sxy, syy = self._totals()
        dof = self.n - 2 * max(1, self.segments + (1 if self._n >= 3 else 0))
        if sxx <= 0 or dof <= 0:
            return math.inf
        resid = max(syy - sxy * sxy / sxx, 0.0)
        return math.sqrt(resid / dof / sxx)


@dataclass(frozen=True)
class PeriodEstimate:
    key: Hashable
    period: float  # s
    se: float  # s
    frames: int

    @property
    def se_ppm(self) -> float:
        return self.se / self.period * 1e6 if self.period > 0 else math.inf


@dataclass
class EcuGroup:
    members: list[PeriodEstimate]
    skew_ppm: float  # deriva respecto al periodo nominal «redondo» más cercano (orientativa)

    @property
    def keys(self) -> list:
        return [m.key for m in self.members]


# ----------------------------------------------------------------------------- estimación
def estimate_from_timestamps(key, t: np.ndarray) -> PeriodEstimate | None:
    """Periodo de un ID a partir de sus marcas de tiempo (para logs completos y el banco)."""
    t = np.asarray(t, dtype=np.float64)
    if t.size < MIN_FRAMES:
        return None
    acc = PeriodAccumulator()
    for v in t:
        acc.update(float(v))
    return _estimate(key, acc)


def _estimate(key, acc: PeriodAccumulator) -> PeriodEstimate | None:
    if acc.n < MIN_FRAMES or acc.period <= 0:
        return None
    return PeriodEstimate(key, acc.period, acc.period_se, acc.n)


def is_periodic(t: np.ndarray) -> bool:
    dt = np.diff(np.asarray(t, dtype=np.float64))
    dt = dt[dt < GAP_FACTOR * np.median(dt) + 1e-3] if dt.size else dt
    return dt.size >= 2 and float(np.mean(dt)) > 0 and float(np.std(dt) / np.mean(dt)) <= MAX_CV


# ----------------------------------------------------------------------------- agrupación
def ratio_mismatch_ppm(a: float, b: float) -> float:
    """Distancia (ppm) de P_a/P_b a la fracción sencilla más cercana."""
    big, small = (a, b) if a >= b else (b, a)
    r = big / small
    frac = Fraction(r).limit_denominator(MAX_DENOMINATOR)
    if frac == 0:
        return math.inf
    return abs(r / float(frac) - 1) * 1e6


def same_clock(a: PeriodEstimate, b: PeriodEstimate, tolerance_ppm: float = TOLERANCE_PPM) -> bool:
    allowed = tolerance_ppm + 4.0 * math.hypot(a.se_ppm, b.se_ppm)
    return ratio_mismatch_ppm(a.period, b.period) <= allowed


NOMINAL_STEP = 0.5e-3  # periodos nominales «redondos»: múltiplos de 0,5 ms


def nominal_skew_ppm(period: float) -> float:
    nominal = max(NOMINAL_STEP, round(period / NOMINAL_STEP) * NOMINAL_STEP)
    return (period / nominal - 1) * 1e6


def group(estimates: Iterable[PeriodEstimate], tolerance_ppm: float = TOLERANCE_PPM,
          max_se_ppm: float = MAX_SE_PPM) -> list[EcuGroup]:
    """Agrupación jerárquica con enlace completo: dos grupos se unen solo si TODAS sus parejas comparten
    reloj. Evita que un ID impreciso haga de puente entre ECUs (el enlace simple encadenaba casi todo).

    IDs con un periodo poco preciso (``se_ppm > max_se_ppm``: pocas tramas, ciclo irregular) quedan en
    un grupo propio, porque no aportan información.
    """
    est = [e for e in estimates if e is not None and math.isfinite(e.se_ppm)]
    usable = [e for e in est if e.se_ppm <= max_se_ppm]
    n = len(usable)
    dist = np.full((n, n), np.inf)
    for i in range(n):
        dist[i, i] = 0.0
        for j in range(i + 1, n):
            d = ratio_mismatch_ppm(usable[i].period, usable[j].period)
            allowed = tolerance_ppm + 4.0 * math.hypot(usable[i].se_ppm, usable[j].se_ppm)
            dist[i, j] = dist[j, i] = d / allowed  # ≤ 1: mismo reloj
    clusters = [[i] for i in range(n)]
    while True:
        best, pair = 1.0, None
        for x in range(len(clusters)):
            for y in range(x + 1, len(clusters)):
                worst = dist[np.ix_(clusters[x], clusters[y])].max()
                if worst <= best:
                    best, pair = worst, (x, y)
        if pair is None:
            break
        x, y = pair
        clusters[x] += clusters.pop(y)
    groups = []
    for members in [[usable[i] for i in c] for c in clusters] + [[e] for e in est if e.se_ppm > max_se_ppm]:
        members.sort(key=lambda e: e.period)
        best_e = min(members, key=lambda e: e.se_ppm)  # el más preciso da la deriva del grupo
        groups.append(EcuGroup(members, nominal_skew_ppm(best_e.period)))
    groups.sort(key=lambda g: (-len(g.members), g.skew_ppm))
    return groups


def estimates_from_store(store) -> list[PeriodEstimate]:
    out = []
    for key, stats in store.messages.items():
        acc = getattr(stats, "timing", None)
        if acc is None or stats.count < MIN_FRAMES:
            continue
        hist = [t for t, _ in list(stats.history)[-400:]]
        if len(hist) > 10 and not is_periodic(np.array(hist)):
            continue
        e = _estimate(key, acc)
        if e is not None:
            out.append(e)
    return out
