"""Propuesta automática de señales (DBC) a partir del tráfico: límites, orden de bytes y signo.

Implementa el pipeline CAN-D (Verma, Bridges, Sosnowski, Hollifield, Iannacone · IEEE TVT 70(10), 2021,
DOI 10.1109/TVT.2021.3092354), en la variante sin aprendizaje automático:

1. **Cortes** (Alg. 1): hay corte a la derecha del bit *i* si ``P(F[n1] | F[i]) < α1`` o
   ``P(F[n2] | F[n1]) − P(F[n1] | F[i]) > α2``, donde *n1* y *n2* son los dos bits siguientes en orden de
   significación y *F* indica que el bit cambia entre tramas consecutivas.
2. **Orden de bytes** (sec. III-B): cada frontera de byte puede ser corte, unión Motorola o unión Intel.
   Se evalúan las combinaciones válidas (577 en 8 bytes) y se elige la de menor coste.
3. **Signo** (Alg. 2, γ = 0,2): según cómo se reparten y cambian los dos bits más significativos.

Todo se calcula a partir de :class:`BitStatistics`, que se acumula de forma incremental durante toda
la captura: READ y CAN-D necesitan del orden de 10⁵ tramas por ID, muchas más de las que guarda el
historial de la interfaz. Convención de bits: posición MSB-first ``p = 8 · byte + (7 − bit)``.

Ver ``docs/research.md``. Ojo: CAN-D tiene patentes asociadas (OSTI 2542501, 2293690); revisar su
alcance antes de distribuir esta función.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

ALPHA1 = 0.01
ALPHA2 = 0.5
BETA = 0.6
GAMMA = 0.2
MIN_TRANSITIONS = 200  # por debajo, la propuesta se marca como poco fiable

C, JB, JL = 0, 1, 2  # tipos de frontera de byte: corte, unión Motorola, unión Intel


# ----------------------------------------------------------------------------- estadística
@dataclass
class BitStatistics:
    """Estadística acumulada de cambios de bit de un ID (o de un ID y un DLC concretos)."""

    width: int  # bits del payload (8 · DLC)
    transitions: int = 0  # pares de tramas consecutivas observados
    co_flips: np.ndarray = field(init=False)  # co_flips[i, j] = nº de transiciones en que cambian i y j
    seen_one: np.ndarray = field(init=False)
    seen_zero: np.ndarray = field(init=False)
    last: np.ndarray | None = None  # última trama (bits) para enlazar lotes

    def __post_init__(self) -> None:
        self.co_flips = np.zeros((self.width, self.width), dtype=np.int64)
        self.seen_one = np.zeros(self.width, dtype=bool)
        self.seen_zero = np.zeros(self.width, dtype=bool)

    def update(self, payloads: np.ndarray) -> None:
        """Añade un lote de tramas (matriz uint8 ``(n, dlc)``) en orden temporal."""
        if payloads.size == 0:
            return
        bits = np.unpackbits(np.ascontiguousarray(payloads, dtype=np.uint8), axis=1)[:, : self.width]
        self.seen_one |= bits.any(axis=0)
        self.seen_zero |= (~bits.astype(bool)).any(axis=0)
        seq = bits if self.last is None else np.vstack([self.last[None, :], bits])
        if seq.shape[0] >= 2:
            flips = (seq[1:] != seq[:-1]).astype(np.float64)
            self.co_flips += np.rint(flips.T @ flips).astype(np.int64)
            self.transitions += flips.shape[0]
        self.last = bits[-1].copy()

    # Probabilidades -----------------------------------------------------------
    @property
    def flip_counts(self) -> np.ndarray:
        return np.diag(self.co_flips)

    @property
    def constant(self) -> np.ndarray:
        """Bits que nunca han cambiado."""
        return self.flip_counts == 0

    def p_flip(self) -> np.ndarray:
        return self.flip_counts / max(1, self.transitions)

    def p_cond(self, j: int, i: int) -> float:
        """P(F[j] | F[i])."""
        ni = self.co_flips[i, i]
        return float(self.co_flips[i, j] / ni) if ni else 0.0

    @property
    def reliable(self) -> bool:
        return self.transitions >= MIN_TRANSITIONS


# ----------------------------------------------------------------------------- orden de bits
def next_bit(i: int, little_endian: bool, width: int) -> int | None:
    """Siguiente bit menos significativo de una señal que pasa por *i* (CAN-D, ec. 1)."""
    if i % 8 != 7:
        return i + 1
    j = i // 8
    if little_endian:
        return 8 * (j - 1) if j >= 1 else None
    return 8 * (j + 1) if 8 * (j + 1) < width else None


def cut_scores(stats: BitStatistics, little_endian: bool) -> np.ndarray:
    """Penalización por NO cortar a la derecha de cada bit: 1 (corte), 0 (unir) o ∞ (corte obligado)."""
    w = stats.width
    const = stats.constant
    f = np.zeros(w)
    for i in range(w):
        n1 = next_bit(i, little_endian, w)
        if const[i] or n1 is None or const[n1]:
            f[i] = math.inf
            continue
        p1 = stats.p_cond(n1, i)
        n2 = next_bit(n1, little_endian, w)
        jump = (stats.p_cond(n2, n1) - p1) if (n2 is not None and not const[n2]) else 0.0
        f[i] = 1.0 if (p1 < ALPHA1 or jump > ALPHA2) else 0.0
    return f


# ----------------------------------------------------------------------------- optimizador
@lru_cache(maxsize=16)
def valid_boundaries(n_bytes: int) -> tuple[tuple[int, ...], ...]:
    """Combinaciones válidas de fronteras de byte (CAN-D, prop. 1): 577 con 8 bytes."""
    out = []
    for v in itertools.product((C, JB, JL), repeat=n_bytes):
        if v and (v[0] == JL or v[-1] == JB):
            continue
        ok = True
        for j in range(n_bytes):
            if v[j] == JB and ((j + 1 < n_bytes and v[j + 1] == JL) or (j + 2 < n_bytes and v[j + 2] == JL)):
                ok = False
                break
        if ok:
            out.append(v)
    return tuple(out)


def _byte_orders(v: tuple[int, ...]) -> list[bool | None] | None:
    """Endianness por byte (True = Intel) impuesta por las uniones; None si queda libre."""
    n = len(v)
    e: list[bool | None] = [None] * n
    for j, kind in enumerate(v):
        pairs = ((j, False), (j + 1, False)) if kind == JB else ((j - 1, True), (j, True)) if kind == JL else ()
        for b, le in pairs:
            if not 0 <= b < n:
                return None
            if e[b] is not None and e[b] != le:
                return None
            e[b] = le
    return e


@dataclass(frozen=True)
class ProposedSignal:
    """Señal propuesta. ``positions`` va de MSB a LSB en orden MSB-first."""

    positions: tuple[int, ...]
    little_endian: bool
    signed: bool = False
    kind: str = "signal"  # "signal", "counter" o "checksum"
    note: str = ""  # p. ej. el algoritmo del checksum

    @property
    def length(self) -> int:
        return len(self.positions)

    def dbc_start(self) -> int:
        """Bit de inicio en convención DBC (Intel: LSB; Motorola: MSB)."""
        p = self.positions[-1] if self.little_endian else self.positions[0]
        return 8 * (p // 8) + (7 - p % 8)


MAX_OPT_BYTES = 8  # 3⁸ combinaciones como mucho; CAN FD se trata por bloques de 8 bytes


def _slice(stats: BitStatistics, lo: int, hi: int) -> BitStatistics:
    sub = BitStatistics(hi - lo, stats.transitions)
    sub.co_flips = stats.co_flips[lo:hi, lo:hi]
    sub.seen_one = stats.seen_one[lo:hi]
    sub.seen_zero = stats.seen_zero[lo:hi]
    return sub


def _shift(s: ProposedSignal, offset: int) -> ProposedSignal:
    return ProposedSignal(tuple(p + offset for p in s.positions), s.little_endian, s.signed, s.kind, s.note)


def tokenize(stats: BitStatistics) -> list[ProposedSignal]:
    """Mejor partición del payload en señales (sin signo todavía). Omite los bits constantes.

    Con más de 8 bytes (CAN FD) se optimiza cada bloque de 8 bytes por separado: una señal que cruce
    de un bloque a otro sale partida.
    """
    if stats.width > 8 * MAX_OPT_BYTES:
        out: list[ProposedSignal] = []
        for lo in range(0, stats.width, 8 * MAX_OPT_BYTES):
            hi = min(stats.width, lo + 8 * MAX_OPT_BYTES)
            out += [_shift(s, lo) for s in tokenize(_slice(stats, lo, hi))]
        return out
    w = stats.width
    n_bytes = w // 8
    f_be = cut_scores(stats, False)
    f_le = cut_scores(stats, True)
    # Coste y nº de cortes del interior de cada byte (bits 0-6) según su orden: no depende de la
    # combinación de fronteras, así que se calcula una vez y el bucle de 577 combinaciones es por byte.
    inner = {}
    for le, f in ((False, f_be), (True, f_le)):
        for j in range(n_bytes):
            seg = f[8 * j : 8 * j + 7]
            inner[j, le] = (float(np.minimum(seg, BETA).sum()), int((seg > BETA).sum()))
    best = None
    for v in valid_boundaries(n_bytes):
        orders = _byte_orders(v)
        if orders is None:
            continue
        cost = 0.0
        cuts = 0
        le_count = 0
        chosen: list[bool] = []
        for j in range(n_bytes):
            le = (inner[j, True][0] < inner[j, False][0]) if orders[j] is None else bool(orders[j])
            chosen.append(le)
            c, k = inner[j, le]
            cost += c
            cuts += k
            if v[j] == C:
                cost += BETA
                cuts += 1
            else:
                pen = (f_be if v[j] == JB else f_le)[8 * j + 7]
                if math.isinf(pen):
                    break
                cost += pen
            le_count += le
        else:
            key = (round(cost, 9), -cuts, le_count)
            if best is None or key < best[0]:
                best = (key, v, chosen)
    assert best is not None  # «todo cortes» siempre es válido
    _, v, chosen = best
    cut = np.zeros(w, dtype=bool)
    for j in range(n_bytes):
        f = f_le if chosen[j] else f_be
        cut[8 * j : 8 * j + 7] = f[8 * j : 8 * j + 7] > BETA
        cut[8 * j + 7] = v[j] == C

    succ: dict[int, int] = {}
    for i in range(w):
        if cut[i]:
            continue
        le = chosen[i // 8]
        if i % 8 == 7:
            le = v[i // 8] == JL
        n1 = next_bit(i, le, w)
        if n1 is not None:
            succ[i] = n1
    has_pred = set(succ.values())
    const = stats.constant
    signals = []
    for head in range(w):
        if head in has_pred:
            continue
        chain = [head]
        while chain[-1] in succ:
            chain.append(succ[chain[-1]])
        if all(const[p] for p in chain):
            continue
        bytes_ = {p // 8 for p in chain}
        if len(bytes_) > 1:
            le = chain[-1] // 8 < chain[0] // 8
        else:
            le = chosen[chain[0] // 8]
        signals.append(ProposedSignal(tuple(chain), le))
    return signals


# ----------------------------------------------------------------------------- signo
def is_signed(values_msb2: np.ndarray) -> bool:
    """Heurística de signo de CAN-D (Alg. 2) sobre la serie de los dos MSB ``(n, 2)``."""
    if values_msb2.shape[0] < 2 or not values_msb2[:, 0].any():
        return False  # el MSB nunca vale 1: con o sin signo se decodifica igual
    b0, b1 = values_msb2[:, 0].astype(bool), values_msb2[:, 1].astype(bool)
    p_center = float(np.mean(b0 != b1))  # (1,0) o (0,1): valores cerca de los extremos
    if p_center == 0:
        return True
    jumps = (~b0[:-1] & ~b1[:-1] & b0[1:] & b1[1:]) | (b0[:-1] & b1[:-1] & ~b0[1:] & ~b1[1:])
    if not jumps.any():
        return False
    return p_center < GAMMA


def assign_signedness(signals: list[ProposedSignal], bits: np.ndarray) -> list[ProposedSignal]:
    """Decide el signo de cada señal de más de 2 bits a partir de tramas recientes (bits MSB-first)."""
    out = []
    for s in signals:
        if s.length > 2 and bits.shape[0] >= 2:
            msb2 = bits[:, [s.positions[0], s.positions[1]]]
            s = ProposedSignal(s.positions, s.little_endian, is_signed(msb2), s.kind, s.note)
        out.append(s)
    return out


# ----------------------------------------------------------------------------- contadores y checksums
CHECKSUM_MIN_HIT = 0.97
COUNTER_MIN_MOVING = 0.8
COUNTER_MIN_STEP1 = 0.95


def _mode_fraction(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    return float(np.bincount(values.astype(np.int64)).max() / values.size)


def _byte_positions(k: int) -> tuple[int, ...]:
    return tuple(range(8 * k, 8 * k + 8))


def _field_positions(k: int, shift: int, width: int) -> tuple[int, ...]:
    """Bits ``shift .. shift+width-1`` del byte *k* (bit 0 = LSB) en posiciones MSB-first, de MSB a LSB."""
    return tuple(8 * k + (7 - b) for b in range(shift + width - 1, shift - 1, -1))


def find_checksums(payloads: np.ndarray) -> list[tuple[int, ...]]:
    """El byte o nibble que hace de checksum, si lo hay (como mucho uno por mensaje).

    Prueba de «residuo constante»: sumado o restado con el resto del mensaje (o con XOR) da siempre lo
    mismo. Cubre sumas y XOR con cualquier offset fijo (que absorbe ID, DLC o complemento), como las de
    Toyota (byte) y Honda (nibble).

    Si la suma de todo el mensaje es constante, **todos** los campos pasan la prueba, no solo el
    checksum. Por eso se elige uno: el que cambia con frecuencia y está más a la derecha (los
    fabricantes lo colocan al final), prefiriendo el nibble al byte si terminan en el mismo bit.
    """
    if payloads.shape[0] < 32:
        return []
    d = payloads.astype(np.int64)
    n_bytes = d.shape[1]
    candidates: list[tuple[int, int, tuple[int, ...]]] = []  # (última posición, prefiere nibble, campo)

    def lively(col: np.ndarray) -> bool:
        return float(np.mean(col[1:] != col[:-1])) >= 0.3 and np.count_nonzero(np.bincount(col)) >= 8

    total = d.sum(axis=1)
    xor_all = np.bitwise_xor.reduce(d, axis=1)
    for k in range(n_bytes):
        col = d[:, k]
        if not lively(col):
            continue
        others = total - col
        if max(_mode_fraction((col + others) % 256), _mode_fraction((col - others) % 256),
               _mode_fraction(col ^ (xor_all ^ col))) >= CHECKSUM_MIN_HIT:
            pos = _byte_positions(k)
            candidates.append((pos[-1], 0, pos))
    nib = np.concatenate([d >> 4, d & 0x0F], axis=1)  # [altos..., bajos...]
    nib_total = nib.sum(axis=1)
    for k in range(n_bytes):
        for half, shift in ((0, 4), (1, 0)):
            col = nib[:, half * n_bytes + k]
            if not lively(col):
                continue
            others = nib_total - col
            if max(_mode_fraction((col + others) % 16), _mode_fraction((col - others) % 16)) >= CHECKSUM_MIN_HIT:
                pos = _field_positions(k, shift, 4)
                candidates.append((pos[-1], 1, pos))
    if not candidates:
        return []
    return [max(candidates)[2]]


def find_counters(payloads: np.ndarray, exclude: set[int] = frozenset()) -> list[tuple[int, ...]]:
    """Campos de 2 a 8 bits dentro de un byte que avanzan +1 (mod 2ⁿ) en casi todas las tramas."""
    n = payloads.shape[0]
    if n < 32:
        return []
    d = payloads.astype(np.int64)
    found: list[tuple[int, ...]] = []
    for k in range(d.shape[1]):
        if np.all(d[:, k] == d[0, k]):
            continue
        done = False
        for width in range(8, 1, -1):
            if done:
                break
            mod = 1 << width
            for shift in range(0, 9 - width):
                pos = _field_positions(k, shift, width)
                if exclude.intersection(pos):
                    continue
                v = (d[:, k] >> shift) & (mod - 1)
                steps = (v[1:] - v[:-1]) % mod
                moving = steps != 0
                if moving.mean() < COUNTER_MIN_MOVING:  # descarte barato primero
                    continue
                if np.count_nonzero(np.bincount(v, minlength=mod)) < min(mod, 8):
                    continue
                if np.mean(steps[moving] == 1) < COUNTER_MIN_STEP1:
                    continue
                if n > 2 * mod and not np.any(v[1:] < v[:-1]):
                    continue
                found.append(pos)
                done = True
                break
    return found


def _split_out(signals: list[ProposedSignal], field: tuple[int, ...], kind: str,
               const: np.ndarray, note: str = "") -> list[ProposedSignal]:
    """Saca ``field`` de las señales que lo contienen y lo añade como señal propia."""
    taken = set(field)
    out: list[ProposedSignal] = []
    for s in signals:
        if not taken.intersection(s.positions):
            out.append(s)
            continue
        piece: list[int] = []
        for p in [*s.positions, None]:
            if p is None or p in taken:
                if piece and not all(const[q] for q in piece):
                    out.append(ProposedSignal(tuple(piece), s.little_endian, s.signed, s.kind))
                piece = []
            else:
                piece.append(p)
    out.append(ProposedSignal(field, False, False, kind, note))
    return out


def find_crc(payloads: np.ndarray, counters: list[tuple[int, ...]], exclude: set[int]) -> tuple[tuple[int, ...], str] | None:
    """Byte con un CRC-8 (ver :mod:`crc`): primero el último, luego el primero y después el resto."""
    from .crc import identify_crc

    d = np.ascontiguousarray(payloads, dtype=np.uint8)
    if d.shape[0] < 64:
        return None
    counter = None
    if counters:  # el contador sirve para el modo «byte mágico por contador»
        c = counters[0]
        counter = (np.unpackbits(d, axis=1)[:, list(c)].astype(np.int64)
                   @ (1 << np.arange(len(c) - 1, -1, -1, dtype=np.int64)))
    n = d.shape[1]
    for k in sorted(range(n), key=lambda k: (k != n - 1, k != 0, -k)):
        pos = _byte_positions(k)
        if exclude.intersection(pos) or np.unique(d[:, k]).size < 64:
            continue
        model = identify_crc(d, k, counter)
        if model is not None:
            return pos, model.name
    return None


def reliability(stats: BitStatistics) -> str:
    """Etiqueta de fiabilidad según las transiciones vistas (convergencia medida en ``bench/``)."""
    if stats.transitions < MIN_TRANSITIONS:
        return "pocos datos"
    return "media" if stats.transitions < 3000 else "alta"


def signal_name(s: ProposedSignal) -> str:
    """Nombre por defecto: COUNTER/CHECKSUM o SIG_<byte>_<bit> del LSB."""
    lsb = s.positions[-1]
    where = f"{lsb // 8}_{7 - lsb % 8}"
    return {"counter": "COUNTER", "checksum": "CHECKSUM"}.get(s.kind, "SIG") + f"_{where}"


def dbc_args(s: ProposedSignal) -> dict:
    """Argumentos para :meth:`SignalDatabase.add_signal` (start, length, byte_order, is_signed)."""
    return {
        "start": s.dbc_start(),
        "length": s.length,
        "byte_order": "little_endian" if s.little_endian else "big_endian",
        "is_signed": s.signed,
    }


def propose(stats: BitStatistics, recent_payloads: np.ndarray | None = None) -> list[ProposedSignal]:
    """Pipeline completo: cortes + orden de bytes, contadores y checksums por valor, y signo.

    ``recent_payloads`` (matriz uint8 de las últimas tramas) permite detectar contadores, checksums y
    signo; sin ella solo se devuelven los límites.
    """
    signals = tokenize(stats)
    if recent_payloads is None or not len(recent_payloads):
        return signals
    recent = np.ascontiguousarray(recent_payloads, dtype=np.uint8)
    const = stats.constant
    checks = find_checksums(recent)
    for chk in checks:
        signals = _split_out(signals, chk, "checksum", const, "suma o XOR")
    counters = find_counters(recent, {p for f in checks for p in f})
    if not checks:
        crc = find_crc(recent, counters, {p for f in counters for p in f})
        if crc is not None:
            signals = _split_out(signals, crc[0], "checksum", const, crc[1])
    for cnt in counters:
        signals = _split_out(signals, cnt, "counter", const)
    bits = np.unpackbits(recent, axis=1)[:, : stats.width]
    return assign_signedness(signals, bits)
