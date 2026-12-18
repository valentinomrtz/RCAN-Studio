"""Heurísticas de ingeniería inversa sobre el histórico de un ID.

- Clasificación de bytes: constante, contador, checksum, flags o señal.
- Detección de contadores rodantes (nibble bajo, nibble alto o byte completo).
- Detección de checksums habituales (suma, XOR, suma + ID, complemento).
- Interpretación de bytes en varios tipos (inspector de datos, como en los editores hex).
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .store import MessageStats

MIN_FRAMES = 24  # muestras mínimas para opinar
WINDOW = 400  # tramas del histórico analizadas


@dataclass(frozen=True, slots=True)
class ByteRole:
    kind: str  # "const" | "counter" | "checksum" | "flags" | "signal" | ""
    detail: str = ""

    @property
    def tag(self) -> str:
        return {"const": "CONST", "counter": "CNT", "checksum": "CHK", "flags": "FLAG", "signal": "SIG"}.get(self.kind, "")


def _recent(stats: MessageStats) -> list[bytes]:
    hist = stats.history
    start = max(0, len(hist) - WINDOW)
    return [hist[i][1] for i in range(start, len(hist))]


def _counter_score(values: Sequence[int], modulo: int) -> float:
    """Fracción de pasos que avanzan exactamente +1 (mod n) entre tramas consecutivas."""
    steps = [(b - a) % modulo for a, b in zip(values, values[1:])]
    moving = [s for s in steps if s != 0]
    # Debe moverse en la mayoría de tramas o en un ritmo estable (contadores que avanzan cada N tramas).
    # Un contador avanza en (casi) todas las tramas; una señal lenta que sube de 1 en 1, no.
    if len(moving) < MIN_FRAMES // 2 or len(moving) < len(steps) * 0.8:
        return 0.0
    if sum(1 for s in moving if s == 1) / len(moving) < 0.95:
        return 0.0
    # Un contador da la vuelta: tiene que haber al menos un salto modulo (wrap) visible si hay datos de sobra.
    wraps = sum(1 for a, b in zip(values, values[1:]) if b < a)
    if len(moving) >= modulo * 2 and wraps == 0:
        return 0.0
    return sum(1 for s in moving if s == 1) / len(moving)


def detect_counter(frames: Sequence[bytes], index: int) -> str:
    vals = [f[index] for f in frames if index < len(f)]
    if len(vals) < MIN_FRAMES:
        return ""
    candidates = [
        ("byte", list(vals), 256),
        ("nibble bajo", [v & 0x0F for v in vals], 16),
        ("nibble alto", [v >> 4 for v in vals], 16),
    ]
    # Campos estrechos (2 y 3 bits) en cualquier posición, p. ej. bits 5:4.
    for width in (3, 2):
        for shift in range(0, 9 - width):
            mask = (1 << width) - 1
            candidates.append((f"bits {shift + width - 1}:{shift}", [(v >> shift) & mask for v in vals], 1 << width))
    best, best_score = "", 0.0
    for name, series, mod in candidates:
        if len(set(series)) < mod if mod <= 8 else len(set(series)) < 8:
            continue
        score = _counter_score(series, mod)
        if score > best_score:
            best, best_score = f"{name} mod {mod}", score
    return best if best_score >= 0.9 else ""


def _checksum_algorithms(arb_id: int) -> dict[str, Callable[[int, int, int], int]]:
    """Cada algoritmo recibe (suma de los otros bytes, XOR de los otros bytes, DLC)."""
    id_sum = (arb_id & 0xFF) + ((arb_id >> 8) & 0xFF) + ((arb_id >> 16) & 0xFF) + ((arb_id >> 24) & 0xFF)
    return {
        "SUM8": lambda s, x, n: s & 0xFF,
        "XOR8": lambda s, x, n: x,
        "SUM8 + ID": lambda s, x, n: (s + id_sum) & 0xFF,
        "SUM8 + ID + DLC": lambda s, x, n: (s + id_sum + n) & 0xFF,
        "~SUM8": lambda s, x, n: (~s) & 0xFF,
        "XOR8 ^ ID": lambda s, x, n: x ^ (id_sum & 0xFF),
    }


def _sum_xor(frame: bytes) -> tuple[int, int]:
    x = 0
    for b in frame:
        x ^= b
    return sum(frame), x


def detect_checksum(frames: Sequence[bytes], index: int, arb_id: int, pre: list[tuple[int, int]] | None = None) -> str:
    """`pre` = (suma, xor) de cada trama completa, para no recalcularlo por cada byte."""
    pre = pre if pre is not None else [_sum_xor(f) for f in frames]
    usable = [(f, sx) for f, sx in zip(frames, pre) if index < len(f)]
    if len(usable) < MIN_FRAMES or len({f[index] for f, _ in usable}) < 4:
        return ""
    for name, algo in _checksum_algorithms(arb_id).items():
        probe = usable[:32]  # descarte rápido
        if sum(1 for f, (s, x) in probe if algo(s - f[index], x ^ f[index], len(f)) == f[index]) < len(probe) * 0.9:
            continue
        hits = sum(1 for f, (s, x) in usable if algo(s - f[index], x ^ f[index], len(f)) == f[index])
        if hits / len(usable) >= 0.97:
            return name
    return ""


# CRC por ID: (tramas al calcularlo, byte, nombre). Probar 256 polinomios cuesta ~0,1 s por byte, así
# que no se repite en cada refresco: solo cuando el ID ha duplicado sus tramas desde el último intento.
_CRC_CACHE: dict[tuple[int, bool], tuple[int, int, str]] = {}


def _detect_crc(stats: MessageStats, frames: Sequence[bytes], candidates: list[int]) -> tuple[int, str]:
    import numpy as np

    from .crc import identify_crc

    key = (stats.arbitration_id, stats.is_extended)
    cached = _CRC_CACHE.get(key)
    if cached is not None and (cached[2] or stats.count < 2 * cached[0]):
        return cached[1], cached[2]
    usable = [f for f in frames if len(f) == stats.dlc]
    found = (-1, "")
    if len(usable) >= 64 and candidates:
        d = np.frombuffer(b"".join(usable), dtype=np.uint8).reshape(len(usable), stats.dlc)
        for i in sorted(candidates, key=lambda i: (i != stats.dlc - 1, i != 0, -i)):  # último, primero, resto
            model = identify_crc(d, i)
            if model is not None:
                found = (i, model.name)
                break
    _CRC_CACHE[key] = (stats.count, *found)
    return found


def classify_bytes(stats: MessageStats) -> list[ByteRole]:
    frames = _recent(stats)
    pre = [_sum_xor(f) for f in frames]
    # El XOR es simétrico: si el XOR de toda la trama es 0, *cualquier* byte "coincide".
    # Se asigna el checksum a un único byte: el último que encaje (convención habitual).
    checksums = {i: detect_checksum(frames, i, stats.arbitration_id, pre) for i in range(stats.dlc)
                 if len(stats.byte_values[i]) > 1}
    xor_bytes = [i for i, name in checksums.items() if name.startswith("XOR")]
    for i in xor_bytes[:-1]:
        checksums[i] = ""
    if not any(checksums.values()) and stats.count >= MIN_FRAMES:
        # Sin suma ni XOR: ¿CRC-8? Candidatos = bytes con muchos valores distintos que no son contador.
        wide = [i for i in range(stats.dlc) if len(stats.byte_values[i]) >= 64 and not detect_counter(frames, i)]
        crc_byte, crc_name = _detect_crc(stats, frames, wide)
        if crc_byte >= 0:
            checksums[crc_byte] = crc_name
    roles: list[ByteRole] = []
    for i in range(stats.dlc):
        uniq = len(stats.byte_values[i])
        if stats.count < MIN_FRAMES:
            roles.append(ByteRole(""))
        elif uniq == 1:
            roles.append(ByteRole("const", f"siempre 0x{stats.data[i]:02X}"))
        elif counter := detect_counter(frames, i):
            roles.append(ByteRole("counter", counter))
        elif checksum := checksums.get(i, ""):
            roles.append(ByteRole("checksum", checksum))
        elif uniq <= 4:
            roles.append(ByteRole("flags", f"{uniq} valores distintos"))
        else:
            roles.append(ByteRole("signal", f"{uniq} valores distintos"))
    return roles


# ----------------------------------------------------------------- inspector
INSPECT_TYPES: tuple[tuple[str, int, str], ...] = (
    ("uint8", 1, "B"),
    ("int8", 1, "b"),
    ("uint16 LE", 2, "<H"),
    ("uint16 BE", 2, ">H"),
    ("int16 LE", 2, "<h"),
    ("int16 BE", 2, ">h"),
    ("uint32 LE", 4, "<I"),
    ("uint32 BE", 4, ">I"),
    ("int32 LE", 4, "<i"),
    ("int32 BE", 4, ">i"),
    ("float32 LE", 4, "<f"),
    ("float32 BE", 4, ">f"),
)


def inspect_value(data: bytes, offset: int) -> list[tuple[str, str]]:
    """Interpreta `data[offset:]` en los tipos más comunes (vacío si no hay bytes suficientes)."""
    out: list[tuple[str, str]] = []
    for name, size, fmt in INSPECT_TYPES:
        chunk = data[offset : offset + size]
        if len(chunk) < size:
            out.append((name, "—"))
            continue
        value = struct.unpack(fmt, chunk)[0]
        out.append((name, f"{value:.6g}" if isinstance(value, float) else str(value)))
    if offset < len(data):
        out.append(("binario", f"{data[offset]:08b}"))
    return out
