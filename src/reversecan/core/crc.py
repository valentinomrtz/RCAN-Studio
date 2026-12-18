"""Identificación de checksums CRC-8 a partir del tráfico, sin conocer init, xorout ni datos extra.

Un CRC es afín sobre GF(2): ``crc(m) = L(m) ⊕ k``, donde ``L`` es el CRC con init = 0 y xorout = 0 y
``k`` depende solo de init, xorout, la longitud y los bytes constantes que se añadan (un byte de ID,
por ejemplo). Basta, pues, calcular ``L`` sobre los demás bytes de cada trama para cada polinomio y
mirar si ``byte_crc ⊕ L`` es constante:

- **Constante en (casi) todas las tramas:** CRC con ese polinomio, y ``k`` engloba init, xorout e ID.
- **Constante para cada valor del contador:** CRC con un «byte mágico» por contador, como el
  AUTOSAR E2E perfil 2 o el de Volkswagen MQB.

Se prueban los 128 polinomios de grado 8 con término independiente, en versiones normal y reflejada,
con tablas vectorizadas en numpy. Catálogo de nombres: reveng (CRC RevEng, «CRC-8» y familia).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

MIN_FRAMES = 32
MIN_HIT = 0.97
MAX_APPENDED = 2  # bytes constantes añadidos tras los datos (data ID de AUTOSAR, byte mágico de VW)
MIN_PER_COUNTER_EVIDENCE = 32  # combinaciones (contador, datos) distintas que exige el modo por contador

# Polinomios con nombre (forma normal, sin el x⁸) — catálogo reveng.
KNOWN = {
    0x07: "CRC-8 (SMBus)",
    0x1D: "CRC-8/SAE-J1850",
    0x2F: "CRC-8/AUTOSAR (8H2F)",
    0x31: "CRC-8/MAXIM",
    0x9B: "CRC-8/WCDMA",
    0x39: "CRC-8/DARC",
    0xD5: "CRC-8/DVB-S2",
    0x4D: "CRC-8/KOOP",
    0xA7: "CRC-8/BLUETOOTH",
}


@dataclass(frozen=True)
class CrcModel:
    poly: int
    reflected: bool
    per_counter: bool  # residuo distinto por valor del contador (byte mágico)
    hit: float  # fracción de tramas que cumplen
    appended: int = 0  # bytes constantes (o mágicos) que se calculan tras los datos

    @property
    def name(self) -> str:
        base = KNOWN.get(self.poly, f"CRC-8 poly 0x{self.poly:02X}")
        if self.reflected:
            base += " reflejado"
        if self.per_counter:
            base += " + byte mágico por contador (E2E)"
        return base


@lru_cache(maxsize=512)
def _table(poly: int, reflected: bool) -> np.ndarray:
    t = np.zeros(256, dtype=np.uint8)
    if reflected:
        rpoly = int(f"{poly:08b}"[::-1], 2)
        for i in range(256):
            c = i
            for _ in range(8):
                c = (c >> 1) ^ rpoly if c & 1 else c >> 1
            t[i] = c
    else:
        for i in range(256):
            c = i
            for _ in range(8):
                c = ((c << 1) ^ poly) & 0xFF if c & 0x80 else (c << 1) & 0xFF
            t[i] = c
    return t


def crc8(data: bytes, poly: int, init: int = 0, xorout: int = 0, reflected: bool = False) -> int:
    """CRC-8 de referencia (para tests y para calcular el valor esperado)."""
    t = _table(poly, reflected)
    c = init
    for b in data:
        c = int(t[c ^ b])
    return c ^ xorout


def _linear(cols: np.ndarray, table: np.ndarray) -> np.ndarray:
    """CRC con init 0 de cada fila de ``cols`` (n, k) uint8."""
    c = np.zeros(cols.shape[0], dtype=np.uint8)
    for j in range(cols.shape[1]):
        c = table[c ^ cols[:, j]]
    return c


def _mode_fraction(v: np.ndarray) -> float:
    return float(np.bincount(v, minlength=256).max() / v.size) if v.size else 0.0


def _per_counter_fraction(residue: np.ndarray, counter: np.ndarray) -> float:
    """Fracción de tramas cuyo residuo coincide con el más frecuente de su valor de contador."""
    good = 0
    for value in np.unique(counter):
        sel = residue[counter == value]
        good += int(np.bincount(sel, minlength=256).max())
    return good / residue.size


def identify_crc(payloads: np.ndarray, crc_byte: int, counter: np.ndarray | None = None) -> CrcModel | None:
    """CRC-8 que protege la trama con el resultado en ``crc_byte``, o None.

    ``counter`` (opcional): valor del contador de cada trama, para el modo «byte mágico por contador».
    Los datos protegidos son los demás bytes, en orden. Init, xorout y los bytes constantes antepuestos
    quedan en el residuo; los añadidos al final (hasta ``MAX_APPENDED``) se prueban aparte.
    """
    d = np.ascontiguousarray(payloads, dtype=np.uint8)
    if d.shape[0] < MIN_FRAMES or not 0 <= crc_byte < d.shape[1]:
        return None
    target = d[:, crc_byte]
    if np.unique(target).size < 16:
        return None  # un CRC reparte sus valores: con pocos distintos no hay forma de afirmarlo
    # Los bytes constantes NO se quitan: la aportación de cada byte depende de su posición. Su efecto
    # (como el de init y xorout) es una constante que queda en el residuo.
    data = np.delete(d, crc_byte, axis=1)
    if data.shape[1] == 0 or np.all(data == data[0]):
        return None
    n_values = np.unique(counter).size if counter is not None else 0
    if counter is not None:
        # Evidencia del modo «byte mágico por contador»: cada combinación (contador, datos) distinta,
        # más allá de la primera de cada valor de contador, es una comprobación de 8 bits. Si los datos
        # apenas cambian dentro de cada valor (mensajes de estado casi fijos), cualquier polinomio
        # «encaja» y no se puede afirmar nada (visto con datos reales de VW: «poly 0x01»).
        pairs = np.unique(np.column_stack([np.asarray(counter, dtype=np.int64), data.astype(np.int64)]), axis=0)
        if pairs.shape[0] - n_values < MIN_PER_COUNTER_EVIDENCE:
            n_values = 0  # desactiva el modo por contador
    best: CrcModel | None = None
    for reflected in (False, True):
        for poly in range(1, 256, 2):
            table = _table(poly, reflected)
            lin = _linear(data, table)
            for extra in range(MAX_APPENDED + 1):
                best = _check(target, lin, poly, reflected, counter, n_values, extra, best)
                if best is not None and not best.per_counter:
                    return best
                lin = table[lin]  # un byte constante más al final: CRC ← T(CRC) ⊕ cte
    return best


def _check(target, lin, poly, reflected, counter, n_values, extra, best):
    """Comprueba un candidato (polinomio + bytes añadidos); devuelve el mejor modelo hasta ahora."""
    residue = target ^ lin
    hit = _mode_fraction(residue)
    if hit >= MIN_HIT:
        return CrcModel(poly, reflected, False, hit, extra)
    # Con un byte mágico por contador, el residuo más frecuente cubre ~1/n_valores de las tramas.
    if counter is None or not 1 < n_values <= 32 or hit <= 0.5 / n_values:
        return best
    pc = _per_counter_fraction(residue, counter)
    # Con muchos valores de contador cualquier cosa «encaja»: se exigen muchas tramas por valor.
    if pc >= MIN_HIT and target.size >= 16 * n_values and (best is None or pc > best.hit):
        return CrcModel(poly, reflected, True, pc, extra)
    return best
