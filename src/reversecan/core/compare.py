"""Comparación de dos capturas (p. ej. reposo vs. con la acción): qué IDs, bits y valores aparecen solo en una.

Equivale a la comparación de ficheros de SavvyCAN: el "notch" del almacén, pero entre dos archivos.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .analysis import classify_bytes
from .frame import CanFrame, MessageKey, format_id
from .sources import load_recording
from .store import MessageStats, MessageStore

PERIOD_REL_THRESHOLD = 0.20  # cambio de ciclo relativo mínimo
PERIOD_ABS_THRESHOLD_MS = 2.0  # y absoluto mínimo (ms)
MAX_VALUES_PER_BYTE = 8  # valores nuevos listados por byte
STATUS_ONLY_A = "solo A"
STATUS_ONLY_B = "solo B"
STATUS_BOTH = "ambas"


@dataclass
class IdDiff:
    key: MessageKey
    status: str
    count_a: int = 0
    count_b: int = 0
    period_a: float = 0.0  # ms
    period_b: float = 0.0  # ms
    period_changed: bool = False
    dlc_a: int = 0
    dlc_b: int = 0
    dlc_changed: bool = False
    bits_only_b: list[tuple[int, int]] = field(default_factory=list)
    bits_only_a: list[tuple[int, int]] = field(default_factory=list)
    values_only_b: dict[int, list[int]] = field(default_factory=dict)
    score: float = 0.0
    summary: str = ""

    @property
    def arbitration_id(self) -> int:
        return self.key[0]

    @property
    def is_extended(self) -> bool:
        return self.key[1]

    @property
    def id_text(self) -> str:
        return format_id(*self.key)


@dataclass
class ComparisonResult:
    diffs: list[IdDiff]
    frames_a: int = 0
    frames_b: int = 0
    ids_a: int = 0
    ids_b: int = 0

    @property
    def only_a(self) -> list[IdDiff]:
        return [d for d in self.diffs if d.status == STATUS_ONLY_A]

    @property
    def only_b(self) -> list[IdDiff]:
        return [d for d in self.diffs if d.status == STATUS_ONLY_B]

    @property
    def relevant(self) -> list[IdDiff]:
        """IDs con alguna diferencia (score > 0)."""
        return [d for d in self.diffs if d.score > 0]

    def to_text(self) -> str:
        lines = [
            "Comparación de capturas",
            f"A: {self.frames_a} tramas, {self.ids_a} IDs",
            f"B: {self.frames_b} tramas, {self.ids_b} IDs",
            f"IDs solo en A: {len(self.only_a)} | solo en B: {len(self.only_b)} | con diferencias: {len(self.relevant)}",
            "",
        ]
        if not self.relevant:
            lines.append("Sin diferencias relevantes.")
        for d in self.relevant:
            lines.append(f"{d.id_text}  [{d.status}]  puntuación {d.score:.0f}  {d.summary}")
        return "\n".join(lines) + "\n"


def format_bits(bits: Sequence[tuple[int, int]], limit: int = 12) -> str:
    """[(2, 3), (2, 4)] -> 'B2.3, B2.4' (recortado con '…')."""
    text = ", ".join(f"B{b}.{bit}" for b, bit in bits[:limit])
    return text + (" …" if len(bits) > limit else "")


def _period_ms(stats: MessageStats) -> float:
    return stats.period * 1000.0


def _volatile_bytes(stats: MessageStats) -> set[int]:
    """Bytes que son contador o checksum (cambian siempre, no aportan información)."""
    return {i for i, role in enumerate(classify_bytes(stats)) if role.kind in ("counter", "checksum")}


def _diff_bits(src: MessageStats, other: MessageStats, skip: set[int]) -> list[tuple[int, int]]:
    """Bits que cambian en `src` y nunca en `other`."""
    out: list[tuple[int, int]] = []
    for byte in range(src.dlc):
        if byte in skip:
            continue
        for bit in range(8):
            i = byte * 8 + bit
            if src.bit_flips[i] > 0 and other.bit_flips[i] == 0:
                out.append((byte, bit))
    return out


def _new_values(b: MessageStats, a: MessageStats, skip: set[int]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for byte in range(b.dlc):
        if byte in skip:
            continue
        new = sorted(b.byte_values[byte] - a.byte_values[byte])
        if new:
            out[byte] = new[:MAX_VALUES_PER_BYTE]
    return out


def _summary(d: IdDiff) -> str:
    if d.status == STATUS_ONLY_B:
        return f"ID nuevo en B ({d.count_b} tramas)"
    if d.status == STATUS_ONLY_A:
        return f"ID desaparece en B ({d.count_a} tramas en A)"
    parts: list[str] = []
    if d.bits_only_b:
        parts.append(f"{len(d.bits_only_b)} bits nuevos en B ({format_bits(d.bits_only_b, 6)})")
    if d.bits_only_a:
        parts.append(f"{len(d.bits_only_a)} bits solo en A")
    if d.values_only_b and not d.bits_only_b:
        parts.append("valores nuevos en " + ", ".join(f"B{i}" for i in d.values_only_b))
    if d.period_changed:
        parts.append(f"ciclo {d.period_a:.1f} -> {d.period_b:.1f} ms")
    if d.dlc_changed:
        parts.append(f"DLC {d.dlc_a} -> {d.dlc_b}")
    return "; ".join(parts) if parts else "sin cambios"


def _score(d: IdDiff) -> float:
    if d.status == STATUS_ONLY_B:
        return 100.0 + min(d.count_b, 100) / 100.0
    if d.status == STATUS_ONLY_A:
        return 50.0
    score = 10.0 * len(d.bits_only_b) + 3.0 * len(d.bits_only_a)
    score += sum(len(v) for v in d.values_only_b.values())
    if d.period_changed:
        score += 15.0
    if d.dlc_changed:
        score += 10.0
    return score


def _period_changed(pa: float, pb: float) -> bool:
    if pa <= 0 or pb <= 0:
        return False
    delta = abs(pb - pa)
    return delta > PERIOD_ABS_THRESHOLD_MS and delta / pa > PERIOD_REL_THRESHOLD


def compare_recordings(
    frames_a: Sequence[CanFrame], frames_b: Sequence[CanFrame], ignore_counters: bool = True
) -> ComparisonResult:
    store_a, store_b = MessageStore(), MessageStore()
    store_a.ingest(frames_a)
    store_b.ingest(frames_b)
    diffs: list[IdDiff] = []
    for key in store_a.messages.keys() | store_b.messages.keys():
        sa, sb = store_a.messages.get(key), store_b.messages.get(key)
        if sa is None and sb is not None:
            d = IdDiff(key, STATUS_ONLY_B, count_b=sb.count, period_b=_period_ms(sb), dlc_b=sb.dlc)
        elif sb is None and sa is not None:
            d = IdDiff(key, STATUS_ONLY_A, count_a=sa.count, period_a=_period_ms(sa), dlc_a=sa.dlc)
        else:
            assert sa is not None and sb is not None
            skip = (_volatile_bytes(sa) | _volatile_bytes(sb)) if ignore_counters else set()
            d = IdDiff(
                key,
                STATUS_BOTH,
                count_a=sa.count,
                count_b=sb.count,
                period_a=_period_ms(sa),
                period_b=_period_ms(sb),
                dlc_a=sa.dlc,
                dlc_b=sb.dlc,
                bits_only_b=_diff_bits(sb, sa, skip),
                bits_only_a=_diff_bits(sa, sb, skip),
                values_only_b=_new_values(sb, sa, skip),
            )
            d.period_changed = _period_changed(d.period_a, d.period_b)
            d.dlc_changed = d.dlc_a != d.dlc_b
        d.score = _score(d)
        d.summary = _summary(d)
        diffs.append(d)
    diffs.sort(key=lambda x: (-x.score, x.key))
    return ComparisonResult(
        diffs, store_a.total_frames, store_b.total_frames, len(store_a.messages), len(store_b.messages)
    )


def compare_files(path_a: str | Path, path_b: str | Path, ignore_counters: bool = True) -> ComparisonResult:
    frames_a, _ = load_recording(path_a)
    frames_b, _ = load_recording(path_b)
    return compare_recordings(frames_a, frames_b, ignore_counters)
