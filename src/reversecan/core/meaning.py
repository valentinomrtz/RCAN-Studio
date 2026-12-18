"""Significado y escala de una señal a partir de una referencia externa (fase 3a).

Dada una magnitud medida por otro medio (velocidad del GPS o de OBD-II, giróscopo, acelerómetro, un
CSV de otro registrador), busca qué señal del bus la representa y con qué factor y offset:

1. Las señales candidatas (propuestas por :mod:`autodbc` o ya definidas en el DBC) se pasan a series
   temporales y, junto con la referencia, se remuestrean a una rejilla común (``RATE`` Hz).
2. **Desfase de reloj.** Un registrador externo tiene su propio reloj. :func:`estimate_offset`
   busca el desfase global por correlación cruzada (FFT) sobre las candidatas: el desfase es común a
   todas, así que se elige el pico más claro.
3. **Ranking.** Para cada candidata, Pearson con un retardo fino (±``FINE_LAG`` s, la latencia propia de
   cada ECU) alrededor del desfase global.
4. **Escala.** Regresión lineal y = a·x + b en el mejor retardo, con R² (LibreCAN, fase 1; CAN-D, paso 4).

Sin dependencias de Qt.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from .autodbc import ProposedSignal

RATE = 10.0  # Hz de la rejilla común
FINE_LAG = 1.0  # s: latencia de cada ECU respecto a la referencia
MIN_POINTS = 50  # puntos de rejilla solapados mínimos
MIN_R = 0.5


@dataclass(frozen=True)
class Candidate:
    """Serie temporal de una señal candidata (valor bruto, sin escalar)."""

    label: str
    key: object  # MessageKey u otro identificador
    t: np.ndarray
    x: np.ndarray
    signal: ProposedSignal | None = None  # si viene de una propuesta
    name: str = ""  # si es una señal del DBC


@dataclass(frozen=True)
class Match:
    candidate: Candidate
    r: float  # Pearson en el mejor retardo (con signo)
    lag: float  # s: la referencia va ``lag`` s por detrás de la señal
    scale: float  # referencia ≈ scale · bruto + offset
    offset: float
    n: int  # puntos usados

    @property
    def r2(self) -> float:
        return self.r * self.r


# ----------------------------------------------------------------------------- series
def decode_raw(payloads: np.ndarray, s: ProposedSignal) -> np.ndarray:
    """Valor bruto de una señal propuesta para cada trama (matriz uint8 ``(n, dlc)``)."""
    bits = np.unpackbits(np.ascontiguousarray(payloads, dtype=np.uint8), axis=1)
    cols = bits[:, list(s.positions)].astype(np.int64)
    weights = 1 << np.arange(s.length - 1, -1, -1, dtype=np.int64)
    v = cols @ weights
    if s.signed and s.length > 1:
        v = np.where(v >= 1 << (s.length - 1), v - (1 << s.length), v)
    return v.astype(np.float64)


def candidates_from_payloads(key, t: np.ndarray, payloads: np.ndarray,
                             signals: Iterable[ProposedSignal], label: str) -> list[Candidate]:
    out = []
    for s in signals:
        if s.kind != "signal" or s.length < 2:
            continue  # contadores, checksums y flags no representan magnitudes continuas
        x = decode_raw(payloads, s)
        if np.ptp(x) == 0:
            continue
        lsb = s.positions[-1]
        out.append(Candidate(f"{label} · {lsb // 8}.{7 - lsb % 8} ({s.length} bits)", key, t, x, signal=s))
    return out


def _grid_values(t: np.ndarray, x: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """Retenido de orden cero sobre la rejilla; NaN fuera del rango de la serie."""
    idx = np.searchsorted(t, grid, "right") - 1
    out = np.full(grid.shape, np.nan)
    ok = (idx >= 0) & (grid <= t[-1] + 1.0)
    out[ok] = x[idx[ok]]
    return out


def _ref_values(t: np.ndarray, y: np.ndarray, grid: np.ndarray) -> np.ndarray:
    out = np.interp(grid, t, y)
    out[(grid < t[0]) | (grid > t[-1])] = np.nan
    return out


def _pearson(a: np.ndarray, b: np.ndarray) -> tuple[float, int]:
    ok = ~(np.isnan(a) | np.isnan(b))
    n = int(ok.sum())
    if n < MIN_POINTS:
        return 0.0, n
    a, b = a[ok], b[ok]
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return (float((a * b).sum()) / den if den > 0 else 0.0), n


# ----------------------------------------------------------------------------- desfase
def estimate_offset(candidates: Sequence[Candidate], ref_t: np.ndarray, ref_y: np.ndarray,
                    max_offset: float = 120.0, top: int = 5) -> tuple[float, float]:
    """Desfase global de reloj (s, ``t_referencia − t_bus``) y su fuerza (|r| del pico).

    Correlación cruzada por FFT de cada candidata con la referencia, ambas tipificadas sobre una
    rejilla común; se elige el pico con mayor |r| promediado entre las ``top`` candidatas que más
    destacan (un desfase real lo comparten varias señales relacionadas).
    """
    ref_t, ref_y = _sorted(ref_t, ref_y)
    if ref_t.size < 2 or not candidates:
        return 0.0, 0.0
    t0 = min(ref_t[0] - max_offset, min(c.t[0] for c in candidates))
    t1 = max(ref_t[-1] + max_offset, max(c.t[-1] for c in candidates))
    n = int((t1 - t0) * RATE) + 1
    if n > 2_000_000:
        raise ValueError("Rango de tiempo demasiado grande para estimar el desfase")
    grid = t0 + np.arange(n) / RATE
    size = 1 << int(np.ceil(np.log2(2 * n)))
    yr = _standardize(_ref_values(ref_t, ref_y, grid))
    fy = np.fft.rfft(yr, size)
    max_k = int(max_offset * RATE)
    curves = []
    for c in candidates:
        xc = _standardize(_grid_values(c.t, c.x, grid))
        cc = np.fft.irfft(np.fft.rfft(xc, size) * np.conj(fy), size)
        # cc[k] = Σ x[i+k]·y[i]; desfase d = t_ref − t_bus → x(t) ≈ y(t + d) → pico en k = −d·RATE
        overlap = np.minimum(np.count_nonzero(~np.isnan(_grid_values(c.t, c.x, grid))),
                             np.count_nonzero(~np.isnan(yr)))
        lags = np.concatenate([cc[size - max_k:], cc[: max_k + 1]]) / max(1, overlap)
        curves.append(np.abs(lags))
    curves = np.array(curves)
    best_rows = np.argsort(curves.max(axis=1))[::-1][:top]
    score = curves[best_rows].mean(axis=0)
    k = int(np.argmax(score))
    lag_samples = k - max_k  # x adelantada k muestras respecto a y
    return float(-lag_samples / RATE), float(curves[best_rows, k].max())


def _standardize(v: np.ndarray) -> np.ndarray:
    ok = ~np.isnan(v)
    out = np.zeros_like(v)
    if ok.sum() > 1:
        s = v[ok].std()
        if s > 0:
            out[ok] = (v[ok] - v[ok].mean()) / s
    return out


def _sorted(t, y) -> tuple[np.ndarray, np.ndarray]:
    t = np.asarray(t, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    order = np.argsort(t, kind="stable")
    t, y = t[order], y[order]
    ok = ~np.isnan(y)
    return t[ok], y[ok]


# ----------------------------------------------------------------------------- ranking
def rank(candidates: Sequence[Candidate], ref_t, ref_y, offset: float = 0.0,
         fine_lag: float = FINE_LAG, min_r: float = MIN_R, limit: int = 20) -> list[Match]:
    """Candidatas ordenadas por |r| con la referencia, con su retardo, factor y offset."""
    ref_t, ref_y = _sorted(ref_t, ref_y)
    if ref_t.size < 2:
        return []
    lags = np.arange(-fine_lag, fine_lag + 1e-9, 1.0 / RATE)
    out: list[Match] = []
    for c in candidates:
        lo = max(c.t[0], ref_t[0] - offset)
        hi = min(c.t[-1], ref_t[-1] - offset)
        if hi - lo < MIN_POINTS / RATE:
            continue
        grid = np.arange(lo, hi, 1.0 / RATE)
        x = _grid_values(c.t, c.x, grid)
        best = (0.0, 0.0, 0)
        for lag in lags:
            r, n = _pearson(x, _ref_values(ref_t, ref_y, grid + offset + lag))
            if abs(r) > abs(best[0]):
                best = (r, lag, n)
        r, lag, n = best
        if abs(r) < min_r:
            continue
        y = _ref_values(ref_t, ref_y, grid + offset + lag)
        ok = ~(np.isnan(x) | np.isnan(y))
        scale, off = fit_linear(x[ok], y[ok])
        out.append(Match(c, r, float(offset + lag), scale, off, n))
    out.sort(key=lambda m: abs(m.r), reverse=True)
    return out[:limit] if limit else out


def _nice_scales(scale: float) -> list[float]:
    """Factores «de DBC» cercanos: {1, 2, 2.5, 5}·10ᵏ y potencias de 2 (1/256…), con el signo de ``scale``."""
    if scale == 0 or not np.isfinite(scale):
        return []
    mag = abs(scale)
    k = int(np.floor(np.log10(mag)))
    out = [m * 10.0**e for e in (k - 1, k, k + 1) for m in (1, 2, 2.5, 5)]
    e2 = int(np.round(np.log2(mag)))
    out += [2.0**e for e in (e2 - 1, e2, e2 + 1)]
    return [float(np.copysign(v, scale)) for v in out]


def fit_linear(x: np.ndarray, y: np.ndarray, tolerance: float = 0.02) -> tuple[float, float]:
    """y ≈ a·x + b. Se prefieren un factor «redondo» y offset 0 si el error (RMS) no crece más de ``tolerance``."""
    xm, ym = x.mean(), y.mean()
    var = float(((x - xm) ** 2).sum())
    if var == 0:
        return 0.0, float(ym)
    a = float(((x - xm) * (y - ym)).sum() / var)
    b = float(ym - a * xm)
    rms = float(np.sqrt(np.mean((y - a * x - b) ** 2)))
    limit = rms * (1 + tolerance) + 1e-12 * max(1.0, float(np.abs(y).max()))
    for cand in sorted(_nice_scales(a), key=lambda v: abs(v - a)):
        if abs(cand - a) > 0.01 * abs(a):
            continue  # solo si está a menos del 1 %
        cb = float(ym - cand * xm)
        if np.sqrt(np.mean((y - cand * x - cb) ** 2)) <= limit:
            a, b = cand, cb
            break
    # Offset despreciable (< 0,5 % del rango, p. ej. por el retardo de la referencia) o que no mejora nada → 0.
    if b != 0 and (abs(b) < 0.005 * float(np.ptp(y)) or np.sqrt(np.mean((y - a * x) ** 2)) <= limit):
        b = 0.0
    return a, b


def find_signal(candidates: Sequence[Candidate], ref_t, ref_y, max_offset: float = 0.0,
                limit: int = 20) -> tuple[list[Match], float]:
    """Todo junto: desfase (si ``max_offset`` > 0) y ranking. Devuelve (coincidencias, desfase)."""
    offset = 0.0
    if max_offset > 0:
        offset, _ = estimate_offset(candidates, np.asarray(ref_t, float), np.asarray(ref_y, float), max_offset)
    return rank(candidates, ref_t, ref_y, offset, limit=limit), offset


# ----------------------------------------------------------------------------- entradas de la app
def candidates_from_store(store, keys=None) -> list[Candidate]:
    """Candidatas a partir de la captura: señales propuestas (autodbc) sobre el historial de cada ID."""
    from .autodbc import propose
    from .diag import is_diag_id
    from .frame import format_id

    out: list[Candidate] = []
    for key, stats in store.messages.items():
        if keys is not None and key not in keys:
            continue
        if is_diag_id(key):
            continue  # el diagnóstico no es el bus del coche (y la respuesta OBD-II «coincidiría» consigo misma)
        bs = stats.bitstats
        if bs is None or bs.constant.all():
            continue
        hist = [(t, d) for t, d in stats.history if 8 * len(d) == bs.width]
        if len(hist) < MIN_POINTS:
            continue
        t = np.fromiter((h[0] for h in hist), dtype=np.float64, count=len(hist))
        payloads = np.frombuffer(b"".join(h[1] for h in hist), dtype=np.uint8).reshape(len(hist), -1)
        signals = propose(bs, payloads[-2000:])
        out += candidates_from_payloads(key, t, payloads, signals, format_id(*key))
    return out


def read_csv_columns(path: str, max_rows: int = 2_000_000) -> dict[str, np.ndarray]:
    """Columnas numéricas de un CSV (separador y decimal detectados: «,», «;», tabulador; «.» o «,»)."""
    import csv

    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        sample = f.read(65536)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(f, dialect)
        header = next(reader, [])
        rows = []
        for i, row in enumerate(reader):
            if i >= max_rows:
                break
            rows.append(row)
    if not header:
        return {}
    names = [h.strip() or f"columna {i + 1}" for i, h in enumerate(header)]
    out: dict[str, np.ndarray] = {}
    comma_decimal = getattr(dialect, "delimiter", ",") != ","
    for i, name in enumerate(names):
        vals = np.full(len(rows), np.nan)
        good = 0
        for j, row in enumerate(rows):
            if i < len(row):
                cell = row[i].strip()
                if comma_decimal:
                    cell = cell.replace(",", ".")
                try:
                    vals[j] = float(cell)
                    good += 1
                except ValueError:
                    pass
        if good >= max(2, len(rows) // 2):
            out[name] = vals
    return out


def guess_time_column(columns: dict[str, np.ndarray]) -> str | None:
    """La primera columna creciente cuyo nombre sugiere tiempo, o la primera creciente."""
    increasing = [n for n, v in columns.items()
                  if np.count_nonzero(~np.isnan(v)) > 2 and np.all(np.diff(v[~np.isnan(v)]) >= 0)]
    for n in increasing:
        if any(w in n.lower() for w in ("time", "tiempo", "timestamp", "t_", "seg", "sec")) or n.lower() == "t":
            return n
    return increasing[0] if increasing else None
