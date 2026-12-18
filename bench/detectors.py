"""Detectores de señales que el banco puede puntuar.

Un detector recibe la matriz de bits MSB-first de un ID, de forma (tramas, 8·dlc), y devuelve una
lista de :class:`SignalLayout`.

Líneas base (fase 1):
- ``constant``: corta solo en los bits constantes, Motorola y sin signo (la «Baseline» de CAN-D).
- ``bytes``: cada byte que cambia es una señal de 8 bits; es lo que la app permite hoy de forma
  directa (graficar bytes).
- ``read``: algoritmo READ (Marchetti y Stabili, IEEE TIFS 2019): corte donde baja la magnitud
  ⌈log10(tasa de cambio)⌉; los contadores y CRC se etiquetan aparte y no cambian los límites.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from .truth import SignalLayout, constant_positions

Detector = Callable[[np.ndarray], list[SignalLayout]]


def flip_rates(bits: np.ndarray) -> np.ndarray:
    """Probabilidad de que cada bit cambie entre tramas consecutivas."""
    if bits.shape[0] < 2:
        return np.zeros(bits.shape[1])
    return np.mean(bits[1:] != bits[:-1], axis=0)


def _runs(mask: np.ndarray) -> list[list[int]]:
    """Tramos contiguos de posiciones con ``mask`` verdadero."""
    out: list[list[int]] = []
    current: list[int] = []
    for p, m in enumerate(mask):
        if m:
            current.append(p)
        elif current:
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def detect_constant(bits: np.ndarray) -> list[SignalLayout]:
    const = constant_positions(bits)
    return [SignalLayout(f"s{r[0]}", tuple(r), False) for r in _runs(~const)]


def detect_bytes(bits: np.ndarray) -> list[SignalLayout]:
    const = constant_positions(bits)
    out = []
    for b in range(bits.shape[1] // 8):
        if not np.all(const[8 * b : 8 * b + 8]):
            out.append(SignalLayout(f"B{b}", tuple(range(8 * b, 8 * b + 8)), False))
    return out


def _magnitude(rate: float) -> float:
    return -math.inf if rate <= 0 else math.ceil(math.log10(rate))


def detect_read(bits: np.ndarray) -> list[SignalLayout]:
    rates = flip_rates(bits)
    mags = [_magnitude(r) for r in rates]
    const = constant_positions(bits)
    out: list[SignalLayout] = []
    start = 0
    n = len(mags)
    for i in range(1, n + 1):
        if i == n or mags[i] < mags[i - 1]:
            seg = list(range(start, i))
            if not np.all(const[seg]):
                # READ deja los bits constantes iniciales como MSB de la señal (no cambian la magnitud)
                out.append(SignalLayout(f"s{start}", tuple(seg), False))
            start = i
    return out


def detect_cand(bits: np.ndarray) -> list[SignalLayout]:
    """CAN-D sin aprendizaje (heurística de cortes + orden de bytes óptimo + signo)."""
    from reversecan.core.autodbc import BitStatistics, propose

    payload = np.packbits(bits, axis=1)
    stats = BitStatistics(bits.shape[1])
    stats.update(payload)
    return [SignalLayout(f"s{s.positions[0]}", s.positions, s.little_endian, s.signed)
            for s in propose(stats, payload[-4000:])]


DETECTORS: dict[str, Detector] = {
    "constant": detect_constant,
    "bytes": detect_bytes,
    "read": detect_read,
    "cand": detect_cand,
}
