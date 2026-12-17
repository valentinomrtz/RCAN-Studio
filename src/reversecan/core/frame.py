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


@dataclass(slots=True, frozen=True)
class TraceQuery:
    """Búsqueda en la traza: ``"c4"``, ``"c4 ?? 1F"``, ``"* 00 FF"``, ``"18fef100x"``.

    El primer término es el ID (``*`` = cualquiera; sufijo ``x`` = extendido). Lo que sigue es un
    patrón de datos desde el byte 0: hex, ``??``/``xx`` comodín de byte y ``?`` comodín de nibble
    (``1?`` = 10..1F). Si el primer término tiene más de dos cifras o el texto empieza por ``*``, se
    interpreta siempre como ID.
    """

    arb_id: int | None
    extended: bool | None
    pattern: tuple[tuple[int, int], ...]  # (máscara, valor) por byte

    def matches(self, frame: CanFrame) -> bool:
        if self.arb_id is not None and frame.arbitration_id != self.arb_id:
            return False
        if self.extended is not None and frame.is_extended != self.extended:
            return False
        if len(self.pattern) > len(frame.data):
            return False
        return all((b & m) == v for b, (m, v) in zip(frame.data, self.pattern))


def parse_trace_query(text: str) -> TraceQuery:
    """Interpreta el texto de búsqueda; lanza ``ValueError`` con un mensaje claro si no es válido."""
    tokens = text.replace(",", " ").split()
    if not tokens:
        raise ValueError("Búsqueda vacía")
    head, rest = tokens[0].lower().removeprefix("0x"), tokens[1:]
    arb_id: int | None = None
    extended: bool | None = None
    if head != "*":
        if head.endswith("x"):
            extended, head = True, head[:-1]
        try:
            arb_id = int(head, 16)
        except ValueError:
            raise ValueError(f"ID no válido: {tokens[0]}") from None
    pattern = []
    for tok in rest:
        tok = tok.lower().removeprefix("0x")
        if tok in ("??", "xx", "*"):
            pattern.append((0, 0))
            continue
        if len(tok) != 2:
            raise ValueError(f"Byte no válido en el patrón: {tok} (usa 2 cifras hex, ?? o x?)")
        mask = value = 0
        for i, ch in enumerate(tok):
            shift = 4 if i == 0 else 0
            if ch in "?x":
                continue
            try:
                nib = int(ch, 16)
            except ValueError:
                raise ValueError(f"Byte no válido en el patrón: {tok}") from None
            mask |= 0xF << shift
            value |= nib << shift
        pattern.append((mask, value))
    return TraceQuery(arb_id, extended, tuple(pattern))
