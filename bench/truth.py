"""Verdad de referencia a partir de un DBC y utilidades de bits compartidas por detectores y métricas."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SignalLayout:
    """Señal colocada en el payload, independiente del formato DBC.

    ``positions`` va de MSB a LSB en orden MSB-first (ver ``bench/__init__``).
    """

    name: str
    positions: tuple[int, ...]
    little_endian: bool
    signed: bool = False

    @property
    def lsb(self) -> int:
        return self.positions[-1]

    @property
    def length(self) -> int:
        return len(self.positions)


def position(bit_number: int) -> int:
    """Número de bit DBC (``8 * byte + bit``, bit 0 = LSB del byte) → posición MSB-first."""
    return 8 * (bit_number // 8) + (7 - bit_number % 8)


def layout_from_dbc(name: str, start: int, length: int, little_endian: bool, signed: bool) -> SignalLayout:
    """Convierte (start, length, orden) de un DBC a posiciones MSB-first, de MSB a LSB."""
    if little_endian:
        # Intel: ``start`` es el LSB y los bits más significativos siguen en números de bit crecientes.
        msb_to_lsb = [position(start + k) for k in range(length - 1, -1, -1)]
    else:
        # Motorola: ``start`` es el MSB; en orden MSB-first las posiciones son contiguas.
        p0 = position(start)
        msb_to_lsb = list(range(p0, p0 + length))
    return SignalLayout(name, tuple(msb_to_lsb), little_endian, signed)


def to_dbc(layout: SignalLayout) -> tuple[int, int, bool]:
    """Inversa de :func:`layout_from_dbc`: (start, length, little_endian) en convención DBC."""
    if layout.little_endian:
        return position(layout.lsb), layout.length, True
    return position(layout.positions[0]), layout.length, False


def boundary_positions(layout: SignalLayout) -> list[int]:
    """Posiciones que terminan un tramo de señal («corte a la derecha»), como en CAN-D.

    Las señales Intel se parten por los límites de byte para puntuar (CAN-D, sec. III-A): dentro de
    un byte el orden de los bits es el mismo en ambas codificaciones.
    """
    if not layout.little_endian:
        return [layout.lsb]
    chunks: dict[int, list[int]] = {}
    for p in layout.positions:
        chunks.setdefault(p // 8, []).append(p)
    return [max(ps) for ps in chunks.values()]


def bits_of(data: np.ndarray) -> np.ndarray:
    """Matriz (n, 8·dlc) de bits MSB-first a partir de una matriz uint8 (n, dlc)."""
    return np.unpackbits(np.ascontiguousarray(data, dtype=np.uint8), axis=1)


def constant_positions(bits: np.ndarray) -> np.ndarray:
    """Máscara de posiciones que no cambian nunca en la traza."""
    if bits.shape[0] == 0:
        return np.ones(bits.shape[1], dtype=bool)
    return np.all(bits == bits[0], axis=0)


def decode(bits: np.ndarray, layout: SignalLayout) -> np.ndarray:
    """Valores enteros de la señal en cada trama (con signo en complemento a dos si procede)."""
    width = layout.length
    out = np.zeros(bits.shape[0], dtype=np.int64)
    for p in layout.positions:
        out = (out << 1) | bits[:, p].astype(np.int64)
    if layout.signed and width > 1:
        out = np.where(out >= 1 << (width - 1), out - (1 << width), out)
    return out


@dataclass
class MessageTruth:
    key: int  # ID de arbitraje
    name: str
    dlc: int
    signals: list[SignalLayout]


def truth_from_dbc(db) -> dict[int, MessageTruth]:
    """Referencia por ID a partir de una base de datos cantools."""
    out: dict[int, MessageTruth] = {}
    for msg in db.messages:
        layouts = []
        for sig in msg.signals:
            if sig.length <= 0:
                continue
            le = sig.byte_order == "little_endian"
            try:
                lay = layout_from_dbc(sig.name, sig.start, sig.length, le, bool(sig.is_signed))
            except Exception:
                continue
            if all(0 <= p < 8 * msg.length for p in lay.positions):
                layouts.append(lay)
        if layouts:
            out[msg.frame_id] = MessageTruth(msg.frame_id, msg.name, msg.length, layouts)
    return out
