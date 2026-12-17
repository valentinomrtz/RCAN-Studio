"""Decodificación de señales a partir de una base de datos DBC/KCD/SYM/ARXML (vía cantools)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .frame import MessageKey


@dataclass(slots=True)
class DecodedSignal:
    name: str
    value: float | int | str
    raw_numeric: float | None
    unit: str
    comment: str


def signal_bit_positions(start: int, length: int, byte_order: str) -> list[tuple[int, int]]:
    """Posiciones (byte, bit) que ocupa una señal. bit 0 = LSB del byte.

    Intel (little endian): `start` es el LSB y los bits crecen linealmente.
    Motorola (big endian): `start` es el MSB en numeración DBC "en diente de sierra".
    """
    out: list[tuple[int, int]] = []
    if byte_order == "little_endian":
        for i in range(start, start + length):
            out.append((i // 8, i % 8))
    else:
        pos = start
        for _ in range(length):
            out.append((pos // 8, pos % 8))
            pos = pos + 15 if pos % 8 == 0 else pos - 1
    return out


def selection_to_signal(a: tuple[int, int], b: tuple[int, int], byte_order: str) -> tuple[int, int]:
    """Convierte dos celdas (byte, bit) arrastradas en (start, length) DBC para ese orden de bytes."""
    if byte_order == "little_endian":
        ia, ib = a[0] * 8 + a[1], b[0] * 8 + b[1]
        lo, hi = min(ia, ib), max(ia, ib)
        return lo, hi - lo + 1
    # Motorola: orden de lectura (byte creciente, bit 7→0)
    ra, rb = a[0] * 8 + (7 - a[1]), b[0] * 8 + (7 - b[1])
    lo, hi = min(ra, rb), max(ra, rb)
    msb_byte, msb_bit = lo // 8, 7 - lo % 8
    return msb_byte * 8 + msb_bit, hi - lo + 1


class SignalDatabase:
    def __init__(self, path: str | None = None):
        import cantools

        self.path = path
        self.name = Path(path).name if path else "sin título.dbc"
        self.modified = False
        if path:
            self._db = cantools.database.load_file(path, strict=False)
        else:
            self._db = cantools.database.can.Database()
        self._reindex()

    def _reindex(self) -> None:
        self._by_key = {}
        for msg in self._db.messages:
            self._by_key[(msg.frame_id, bool(msg.is_extended_frame))] = msg

    def __len__(self) -> int:
        return len(self._by_key)

    def message(self, key: MessageKey):
        return self._by_key.get(key)

    def message_name(self, key: MessageKey) -> str:
        msg = self._by_key.get(key)
        return msg.name if msg is not None else ""

    def signal_names(self, key: MessageKey) -> list[str]:
        msg = self._by_key.get(key)
        return [s.name for s in msg.signals] if msg is not None else []

    def decode(self, key: MessageKey, data: bytes) -> list[DecodedSignal]:
        msg = self._by_key.get(key)
        if msg is None:
            return []
        numeric = self._decode_raw(msg, data, choices=False)
        labelled = self._decode_raw(msg, data, choices=True)
        out: list[DecodedSignal] = []
        for sig in msg.signals:
            if sig.name not in numeric:
                continue
            num = numeric[sig.name]
            label = labelled.get(sig.name, num)
            out.append(
                DecodedSignal(
                    name=sig.name,
                    value=str(label) if not isinstance(label, (int, float)) else label,
                    raw_numeric=float(num) if isinstance(num, (int, float)) else None,
                    unit=sig.unit or "",
                    comment=sig.comment or "",
                )
            )
        return out

    def signal_layout(self, key: MessageKey) -> list[tuple[str, list[tuple[int, int]]]]:
        """[(nombre, [(byte, bit), ...]), ...] para dibujar las señales sobre el mapa de bits."""
        msg = self._by_key.get(key)
        if msg is None:
            return []
        return [(s.name, signal_bit_positions(s.start, s.length, s.byte_order)) for s in msg.signals]

    def add_signal(
        self,
        key: MessageKey,
        dlc: int,
        name: str,
        start: int,
        length: int,
        byte_order: str = "little_endian",
        is_signed: bool = False,
        scale: float = 1.0,
        offset: float = 0.0,
        unit: str = "",
    ) -> None:
        from cantools.database.can import Message, Signal
        from cantools.database.conversion import BaseConversion

        if not name.isidentifier():
            raise ValueError("El nombre debe ser un identificador válido (letras, números y _)")
        if length < 1 or length > 64:
            raise ValueError("La longitud debe estar entre 1 y 64 bits")
        msg = self._by_key.get(key)
        created = msg is None
        if created:
            arb_id, ext = key
            msg = Message(
                frame_id=arb_id,
                name=f"MSG_{arb_id:X}",
                length=max(1, dlc),
                signals=[],
                is_extended_frame=ext,
                strict=False,
            )
        if any(s.name == name for s in msg.signals):
            raise ValueError(f"Ya existe una señal '{name}' en {msg.name}")
        signal = Signal(
            name=name,
            start=start,
            length=length,
            byte_order=byte_order,
            is_signed=is_signed,
            conversion=BaseConversion.factory(scale=scale, offset=offset),
            unit=unit or None,
        )
        old_length = msg.length
        msg.length = max(msg.length, dlc)  # el tráfico real puede ser más largo que el DBC
        msg.signals.append(signal)
        try:
            msg.refresh(strict=True)  # valida solapes y que la señal quepa en el mensaje
        except Exception as exc:  # noqa: BLE001 - se deshace el cambio y se informa
            msg.signals.remove(signal)
            msg.length = old_length
            msg.refresh(strict=False)
            raise ValueError(f"La señal no es válida para {msg.name}: {exc}") from exc
        if created:
            self._db.messages.append(msg)
        self._db.refresh()
        self._reindex()
        self.modified = True

    def remove_signal(self, key: MessageKey, name: str) -> None:
        msg = self._by_key.get(key)
        if msg is None:
            return
        msg.signals[:] = [s for s in msg.signals if s.name != name]
        msg.refresh(strict=False)
        self.modified = True

    def save(self, path: str) -> None:
        import cantools

        cantools.database.dump_file(self._db, path)
        self.path = path
        self.name = Path(path).name
        self.modified = False

    def decode_numeric(self, key: MessageKey, data: bytes) -> dict[str, float]:
        msg = self._by_key.get(key)
        if msg is None:
            return {}
        values = self._decode_raw(msg, data, choices=False)
        return {k: float(v) for k, v in values.items() if isinstance(v, (int, float))}

    @staticmethod
    def _decode_raw(msg, data: bytes, choices: bool) -> dict:
        try:
            return msg.decode(data, decode_choices=choices, scaling=True, allow_truncated=True)
        except Exception:  # noqa: BLE001 - trama no compatible con la definición: no se decodifica
            return {}
