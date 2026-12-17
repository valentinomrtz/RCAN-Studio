"""Representación inmutable de una trama CAN, independiente de la librería de hardware."""

from __future__ import annotations

from dataclasses import dataclass

MessageKey = tuple[int, bool]
"""Identifica un mensaje: (arbitration_id, is_extended)."""


@dataclass(slots=True, frozen=True)
class CanFrame:
    timestamp: float
    arbitration_id: int
    data: bytes
    is_extended: bool = False
    is_fd: bool = False
    is_rx: bool = True
    channel: str = ""

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def key(self) -> MessageKey:
        return (self.arbitration_id, self.is_extended)


def format_id(arbitration_id: int, is_extended: bool) -> str:
    return f"{arbitration_id:08X}" if is_extended else f"{arbitration_id:03X}"


def format_data(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def parse_hex_bytes(text: str) -> bytes:
    """Convierte '01 A2 ff', '01A2FF' o '01,a2,ff' en bytes. Lanza ValueError si no es válido."""
    cleaned = text.replace(",", " ").replace("0x", " ").replace("0X", " ").split()
    if len(cleaned) == 1 and len(cleaned[0]) > 2:
        token = cleaned[0]
        if len(token) % 2:
            raise ValueError("Número impar de dígitos hexadecimales")
        cleaned = [token[i : i + 2] for i in range(0, len(token), 2)]
    if any(len(tok) > 2 for tok in cleaned):
        raise ValueError("Cada byte debe tener como máximo 2 dígitos hexadecimales")
    out = bytes(int(tok, 16) for tok in cleaned)
    if len(out) > 64:
        raise ValueError("Máximo 64 bytes (CAN FD)")
    return out


def estimate_frame_bits(frame: CanFrame) -> int:
    """Bits aproximados en el bus (incluye ~20 % de bit stuffing). Útil para estimar la carga."""
    overhead = 67 if frame.is_extended else 47
    return int((overhead + 8 * frame.dlc) * 1.2)
