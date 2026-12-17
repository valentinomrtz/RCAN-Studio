"""Buscador de señales: comparar estados, búsqueda por rango y correlación con una referencia.

Inspirado en "Range State" / "Find Signal" de SavvyCAN y en el buscador de Cabana. Sin Qt; vectorizado con numpy.

- `compare_states`: el usuario captura el estado A (p. ej. freno suelto) y B (freno pulsado) como intervalos de
  tiempo; se devuelven los bits/bytes/palabras que distinguen ambos estados.
- `find_in_range` / `refine`: búsqueda tipo "escáner de memoria": "vale 50 ahora"... "ahora vale 80".
- `correlate`: correlación de Pearson de cada campo con una señal de referencia (p. ej. la velocidad GPS).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .analysis import classify_bytes
from .frame import MessageKey, format_id
from .store import MessageStats, MessageStore

BIT_PURITY = 0.95  # fracción mínima de tramas con el mismo valor de bit dentro de una ventana
MIN_EFFECT = 1.0  # d de Cohen mínima para una candidata analógica
EPS = 0.5  # suelo de la desviación (la resolución de un byte; x256 en palabras) para no disparar d
WORD_MARGIN = 0.1  # un campo de 16 bits debe superar a sus bytes por este margen
NEW_ID_SCORE = 0.9
MIN_CORR_POINTS = 8
FIELDS_DEFAULT = ("byte", "u16le", "u16be")


# ------------------------------------------------------------------------------ modelos
@dataclass(frozen=True, slots=True)
class Candidate:
    key: MessageKey
    kind: str  # "bit" | "byte" | "u16le" | "u16be" | "id"
    byte_index: int  # -1 para "id"
    bit: int | None
    mean_a: float
    mean_b: float
    score: float  # 0..1
    description: str


@dataclass(frozen=True, slots=True)
class RangeHit:
    key: MessageKey
    field: str  # "byte" | "u16le" | "u16be"
    byte_index: int
    value: int


@dataclass(frozen=True, slots=True)
class Correlation:
    key: MessageKey
    field: str
    byte_index: int
    r: float


# ------------------------------------------------------------------------------ utilidades
def _arrays(stats: MessageStats) -> tuple[np.ndarray, np.ndarray]:
    """(timestamps (n,), datos (n, W) uint8) del histórico; rellena con ceros si el DLC varía."""
    hist = stats.history
    n = len(hist)
    if n == 0:
        return np.empty(0), np.empty((0, 0), dtype=np.uint8)
    ts = np.fromiter((t for t, _ in hist), dtype=np.float64, count=n)
    lengths = {len(d) for _, d in hist}
    if len(lengths) == 1:
        width = lengths.pop()
        data = np.frombuffer(b"".join(d for _, d in hist), dtype=np.uint8).reshape(n, width)
    else:
        width = max(lengths)
        data = np.frombuffer(b"".join(d.ljust(width, b"\x00") for _, d in hist), dtype=np.uint8).reshape(n, width)
    return ts, data


def _fields(data: np.ndarray, fields: Sequence[str]) -> list[tuple[str, np.ndarray]]:
    """Matrices (n, k) float64 por tipo de campo; la columna j corresponde a byte_index = j."""
    out: list[tuple[str, np.ndarray]] = []
    if data.shape[1] == 0:
        return out
    wide = data.astype(np.int32)
    if "byte" in fields:
        out.append(("byte", wide.astype(np.float64)))
    if data.shape[1] >= 2:
        if "u16le" in fields:
            out.append(("u16le", (wide[:, :-1] | (wide[:, 1:] << 8)).astype(np.float64)))
        if "u16be" in fields:
            out.append(("u16be", ((wide[:, :-1] << 8) | wide[:, 1:]).astype(np.float64)))
    return out


def _skip_mask(stats: MessageStats, width: int) -> np.ndarray:
    """True en los bytes que son contador o checksum (no informativos)."""
    mask = np.zeros(width, dtype=bool)
    try:
        roles = classify_bytes(stats)
    except Exception:  # noqa: BLE001 - sin roles se trata todo como señal
        return mask
    for i, role in enumerate(roles[:width]):
        if role.kind in ("counter", "checksum"):
            mask[i] = True
    return mask


def _window(ts: np.ndarray, interval: tuple[float, float]) -> slice:
    lo, hi = (interval[0], interval[1]) if interval[0] <= interval[1] else (interval[1], interval[0])
    return slice(int(np.searchsorted(ts, lo, "left")), int(np.searchsorted(ts, hi, "right")))


def _label(key: MessageKey) -> str:
    return format_id(*key)


def _fmt(v: float) -> str:
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


# ------------------------------------------------------------------------------ comparar estados
def compare_states(
    store: MessageStore,
    a: tuple[float, float],
    b: tuple[float, float],
    min_frames: int = 5,
    limit: int = 50,
) -> list[Candidate]:
    """Candidatas que distinguen la ventana A de la B, ordenadas por puntuación descendente."""
    result: list[Candidate] = []
    for key, stats in store.messages.items():
        ts, data = _arrays(stats)
        if ts.size == 0:
            continue
        sa, sb = _window(ts, a), _window(ts, b)
        na, nb = sa.stop - sa.start, sb.stop - sb.start
        if nb >= 1 and na == 0:
            result.append(Candidate(key, "id", -1, None, 0.0, float(nb), NEW_ID_SCORE,
                                    f"ID {_label(key)}: aparece solo en B ({nb} tramas)"))
            continue
        if na < min_frames or nb < min_frames:
            continue
        da, db = data[sa], data[sb]
        found = _compare_id(key, stats, da, db)
        result.extend(found)
    result.sort(key=lambda c: c.score, reverse=True)
    return result[:limit] if limit else result


def _compare_id(key: MessageKey, stats: MessageStats, da: np.ndarray, db: np.ndarray) -> list[Candidate]:
    width = da.shape[1]
    out: list[Candidate] = []
    # --- bits
    pa = np.unpackbits(da, axis=1, bitorder="little").reshape(len(da), width, 8).mean(axis=0)
    pb = np.unpackbits(db, axis=1, bitorder="little").reshape(len(db), width, 8).mean(axis=0)
    pur_a, pur_b = np.maximum(pa, 1 - pa), np.maximum(pb, 1 - pb)
    val_a, val_b = pa >= 0.5, pb >= 0.5
    bit_ok = (pur_a >= BIT_PURITY) & (pur_b >= BIT_PURITY) & (val_a != val_b)
    # --- bytes y palabras
    fa, fb = _fields(da, FIELDS_DEFAULT), _fields(db, FIELDS_DEFAULT)
    scored: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for (name, xa), (_, xb) in zip(fa, fb):
        ma, mb = xa.mean(axis=0), xb.mean(axis=0)
        pooled = np.sqrt((xa.var(axis=0) + xb.var(axis=0)) / 2)
        d = np.abs(mb - ma) / (pooled + (EPS if name == "byte" else EPS * 256))
        scored[name] = (ma, mb, d)
    if not bit_ok.any() and not any((d >= MIN_EFFECT).any() for _, _, d in scored.values()):
        return out

    skip = _skip_mask(stats, width)
    bit_bytes: set[int] = set()
    for byte, bit in zip(*np.nonzero(bit_ok)):
        byte, bit = int(byte), int(bit)
        if skip[byte]:
            continue
        va, vb = int(val_a[byte, bit]), int(val_b[byte, bit])
        score = float(min(pur_a[byte, bit], pur_b[byte, bit]))
        out.append(Candidate(key, "bit", byte, bit, float(va), float(vb), score,
                             f"B{byte} bit {bit}: {va} → {vb}"))
        bit_bytes.add(byte)

    byte_scores = np.zeros(width)
    if "byte" in scored:
        ma, mb, d = scored["byte"]
        byte_scores = d / (d + 2)
        for i in range(width):
            if skip[i] or d[i] < MIN_EFFECT:
                continue
            # Si el cambio es un solo bit, ya lo explica la candidata binaria.
            if i in bit_bytes and _is_single_bit(da[:, i], db[:, i]):
                continue
            out.append(Candidate(key, "byte", i, None, float(ma[i]), float(mb[i]), float(byte_scores[i]),
                                 f"B{i}: {_fmt(ma[i])} → {_fmt(mb[i])}"))
    for name in ("u16le", "u16be"):
        if name not in scored:
            continue
        ma, mb, d = scored[name]
        scores = d / (d + 2)
        for i in range(width - 1):
            if skip[i] or skip[i + 1] or d[i] < MIN_EFFECT:
                continue
            if scores[i] <= max(byte_scores[i], byte_scores[i + 1]) + WORD_MARGIN:
                continue
            tag = "LE" if name == "u16le" else "BE"
            out.append(Candidate(key, name, i, None, float(ma[i]), float(mb[i]), float(scores[i]),
                                 f"B{i}-B{i + 1} (u16 {tag}): {_fmt(ma[i])} → {_fmt(mb[i])}"))
    return out


def _is_single_bit(xa: np.ndarray, xb: np.ndarray) -> bool:
    """Ambas ventanas casi constantes y los valores dominantes difieren en un único bit."""
    ma = int(np.bincount(xa).argmax())
    mb = int(np.bincount(xb).argmax())
    diff = ma ^ mb
    return diff != 0 and (diff & (diff - 1)) == 0


# ------------------------------------------------------------------------------ rango
def _row_at(stats: MessageStats, at: float | None) -> bytes | None:
    if not stats.history:
        return None
    if at is None:
        return stats.history[-1][1]
    ts, _ = _arrays(stats)
    i = int(np.searchsorted(ts, at, "right")) - 1
    return stats.history[i][1] if i >= 0 else None


def _row_values(row: bytes, fields: Sequence[str]) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    if "byte" in fields:
        out.extend(("byte", i, v) for i, v in enumerate(row))
    for i in range(len(row) - 1):
        if "u16le" in fields:
            out.append(("u16le", i, row[i] | (row[i + 1] << 8)))
        if "u16be" in fields:
            out.append(("u16be", i, (row[i] << 8) | row[i + 1]))
    return out


def find_in_range(
    store: MessageStore,
    lo: float,
    hi: float,
    fields: Sequence[str] = FIELDS_DEFAULT,
    at: float | None = None,
) -> list[RangeHit]:
    """Campos cuyo valor en el instante `at` (None = último) está dentro de [lo, hi]."""
    hits: list[RangeHit] = []
    for key, stats in store.messages.items():
        row = _row_at(stats, at)
        if row is None:
            continue
        hits.extend(RangeHit(key, f, i, v) for f, i, v in _row_values(row, fields) if lo <= v <= hi)
    return hits


def refine(
    hits: Sequence[RangeHit], store: MessageStore, lo: float, hi: float, at: float | None = None
) -> list[RangeHit]:
    """Conserva solo las coincidencias que siguen en [lo, hi] (con su valor actualizado)."""
    rows: dict[MessageKey, bytes | None] = {}
    out: list[RangeHit] = []
    for h in hits:
        if h.key not in rows:
            stats = store.messages.get(h.key)
            rows[h.key] = _row_at(stats, at) if stats is not None else None
        row = rows[h.key]
        if row is None:
            continue
        value = next((v for f, i, v in _row_values(row, (h.field,)) if i == h.byte_index), None)
        if value is not None and lo <= value <= hi:
            out.append(RangeHit(h.key, h.field, h.byte_index, value))
    return out


# ------------------------------------------------------------------------------ correlación
def correlate(
    store: MessageStore,
    ref_t: Sequence[float],
    ref_y: Sequence[float],
    fields: Sequence[str] = FIELDS_DEFAULT,
    min_abs: float = 0.5,
    limit: int = 30,
) -> list[Correlation]:
    """Pearson entre cada campo (retenido de orden cero sobre `ref_t`) y la referencia."""
    t = np.asarray(ref_t, dtype=np.float64)
    y = np.asarray(ref_y, dtype=np.float64)
    if t.size < MIN_CORR_POINTS or t.size != y.size:
        return []
    order = np.argsort(t, kind="stable")
    t, y = t[order], y[order]
    result: list[Correlation] = []
    for key, stats in store.messages.items():
        ts, data = _arrays(stats)
        if ts.size == 0:
            continue
        idx = np.searchsorted(ts, t, "right") - 1
        valid = idx >= 0
        if int(valid.sum()) < MIN_CORR_POINTS:
            continue
        yy = y[valid]
        yc = yy - yy.mean()
        ys = float(np.sqrt((yc**2).sum()))
        if ys < 1e-12:
            continue
        sampled = data[idx[valid]]
        for name, x in _fields(sampled, fields):
            xc = x - x.mean(axis=0)
            xs = np.sqrt((xc**2).sum(axis=0))
            with np.errstate(divide="ignore", invalid="ignore"):
                r = (xc * yc[:, None]).sum(axis=0) / (xs * ys)
            r = np.where(xs < 1e-9, 0.0, r)
            for i in np.nonzero(np.abs(r) >= min_abs)[0]:
                result.append(Correlation(key, name, int(i), float(r[i])))
    result.sort(key=lambda c: abs(c.r), reverse=True)
    return result[:limit] if limit else result
