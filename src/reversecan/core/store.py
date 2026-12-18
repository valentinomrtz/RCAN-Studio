"""Almacén de mensajes: estadísticas por ID, detección de cambios a nivel de byte y bit, histórico.

Es el corazón del análisis de ingeniería inversa: saber qué bytes cambian, con qué frecuencia
y en qué dirección permite localizar contadores, checksums, señales y flags.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

from .autodbc import BitStatistics
from .ecu_map import PeriodAccumulator
from .frame import CanFrame, MessageKey, estimate_frame_bits

MAX_BYTES = 64  # CAN FD
DEFAULT_HISTORY = 6000  # tramas guardadas por ID para gráficas
DEFAULT_TRACE = 20000  # tramas guardadas en la traza cronológica
BITSTATS_BATCH = 256  # tramas acumuladas antes de actualizar la estadística de bits (vectorizada)


class MessageStats:
    """Estado acumulado de un identificador CAN."""

    __slots__ = (
        "arbitration_id",
        "bit_flips",
        "_bitstats",
        "_pending",
        "timing",
        "byte_change_count",
        "byte_change_dir",
        "byte_change_ts",
        "byte_values",
        "count",
        "data",
        "first_ts",
        "history",
        "is_extended",
        "is_fd",
        "last_ts",
        "period",
        "ref_flips",
        "ref_count",
        "new_since_ref",
        "dt_min",
        "dt_max",
        "jitter_ema",
    )

    def __init__(self, arbitration_id: int, is_extended: bool, history: int = DEFAULT_HISTORY):
        self.arbitration_id = arbitration_id
        self.is_extended = is_extended
        self.is_fd = False
        self.count = 0
        self.first_ts = 0.0
        self.last_ts = 0.0
        self.data = b""
        self.period = 0.0  # segundos, media móvil exponencial
        self.byte_change_ts = [float("-inf")] * MAX_BYTES
        self.byte_change_dir = [0] * MAX_BYTES  # +1 sube, -1 baja
        self.byte_change_count = [0] * MAX_BYTES
        self.bit_flips = [0] * (MAX_BYTES * 8)  # índice = byte * 8 + bit (bit 0 = LSB)
        self.byte_values: list[set[int]] = [set() for _ in range(MAX_BYTES)]
        self.history: deque[tuple[float, bytes]] = deque(maxlen=history)
        self.ref_flips: list[int] | None = None  # copia de bit_flips al fijar la referencia
        self.ref_count = 0
        self.new_since_ref = False  # ID que apareció después de fijar la referencia
        self.dt_min = float("inf")  # ciclo mínimo observado (TMin), s
        self.dt_max = 0.0  # ciclo máximo observado (TMax), s
        self.jitter_ema = 0.0
        self._bitstats: BitStatistics | None = None  # estadística de toda la captura (no solo del historial)
        self._pending: list[bytes] = []
        self.timing = PeriodAccumulator()  # periodo exacto (deriva del reloj de la ECU) para el mapa de ECUs

    @property
    def key(self) -> MessageKey:
        return (self.arbitration_id, self.is_extended)

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def frequency(self) -> float:
        return 1.0 / self.period if self.period > 0 else 0.0

    def update(self, frame: CanFrame) -> None:
        new = frame.data
        if self.count == 0:
            self.first_ts = frame.timestamp
        else:
            dt = frame.timestamp - self.last_ts
            # Un hueco enorme (pausa de captura, bus parado) no es un ciclo: no contamina las estadísticas.
            gap = self.period > 0 and self.count > 3 and dt > max(50 * self.period, 1.0)
            if dt > 0 and not gap:
                self.period = dt if self.count == 1 else self.period * 0.9 + dt * 0.1
                # Jitter = media móvil de |dt - ciclo|: se recupera tras una pausa puntual.
                dev = abs(dt - self.period)
                self.jitter_ema = dev if self.count == 1 else self.jitter_ema * 0.95 + dev * 0.05
                self.dt_min = min(self.dt_min, dt)
                self.dt_max = max(self.dt_max, dt)
            old = self.data
            for i in range(max(len(old), len(new))):
                o = old[i] if i < len(old) else 0
                n = new[i] if i < len(new) else 0
                diff = o ^ n
                if diff:
                    self.byte_change_ts[i] = frame.timestamp
                    self.byte_change_dir[i] = 1 if n > o else -1
                    self.byte_change_count[i] += 1
                    base = i * 8
                    bit = 0
                    while diff:
                        if diff & 1:
                            self.bit_flips[base + bit] += 1
                        diff >>= 1
                        bit += 1
        for i, b in enumerate(new):
            values = self.byte_values[i]
            if len(values) < 257:
                values.add(b)
        self.is_fd = self.is_fd or frame.is_fd
        self.count += 1
        self.last_ts = frame.timestamp
        self.data = new
        self.history.append((frame.timestamp, new))
        self.timing.update(frame.timestamp)
        if new:
            if self._pending and len(self._pending[0]) != len(new):
                self._flush_bits()
            self._pending.append(new)
            if len(self._pending) >= BITSTATS_BATCH:
                self._flush_bits()

    def _flush_bits(self) -> None:
        if not self._pending:
            return
        import numpy as np

        width = 8 * len(self._pending[0])
        if self._bitstats is None or self._bitstats.width != width:
            self._bitstats = BitStatistics(width)  # cambio de DLC: se empieza de cero
        payload = np.frombuffer(b"".join(self._pending), dtype=np.uint8).reshape(len(self._pending), -1)
        self._bitstats.update(payload)
        self._pending.clear()

    @property
    def bitstats(self) -> BitStatistics | None:
        """Estadística de cambios de bit (co-cambios) de toda la captura, para proponer señales."""
        self._flush_bits()
        return self._bitstats

    # ------------------------------------------------------- referencia (notch)
    def set_reference(self) -> None:
        self.ref_flips = list(self.bit_flips)
        self.ref_count = self.count
        self.new_since_ref = False

    def clear_reference(self) -> None:
        self.ref_flips = None
        self.new_since_ref = False

    def changed_since_ref(self, byte_index: int, bit: int) -> bool:
        """Bit que estaba quieto durante la referencia y ha cambiado después (notch de SavvyCAN)."""
        if self.ref_flips is None:
            return False
        i = byte_index * 8 + bit
        return self.ref_flips[i] == 0 and self.bit_flips[i] > 0

    def bytes_changed_since_ref(self) -> list[int]:
        return [b for b in range(self.dlc) if any(self.changed_since_ref(b, bit) for bit in range(8))]

    @property
    def jitter(self) -> float:
        """Desviación media del ciclo (s)."""
        return self.jitter_ema

    @property
    def cycle_min(self) -> float:
        return self.dt_min if self.dt_min != float("inf") else 0.0

    @property
    def cycle_max(self) -> float:
        return self.dt_max

    def bit_flip_ratio(self, byte_index: int, bit: int) -> float:
        """Fracción de tramas en las que ese bit cambió (0..1)."""
        if self.count < 2:
            return 0.0
        return self.bit_flips[byte_index * 8 + bit] / (self.count - 1)


class MessageStore:
    """Recibe lotes de tramas y mantiene estadísticas por ID y una traza cronológica."""

    def __init__(self, history: int = DEFAULT_HISTORY, trace_size: int = DEFAULT_TRACE):
        self._history = history
        self.messages: dict[MessageKey, MessageStats] = {}
        self.trace: deque[CanFrame] = deque(maxlen=trace_size)
        self.total_frames = 0
        self.total_bits = 0
        self.t0: float | None = None
        self.latest_ts = 0.0
        self.reference_ts: float | None = None
        self.error_frames = 0
        self.remote_frames = 0
        self.ext_frames = 0

    @property
    def has_reference(self) -> bool:
        return self.reference_ts is not None

    def set_reference(self) -> None:
        """Marca el estado actual como 'ruido de fondo': a partir de aquí se resalta solo lo nuevo."""
        self.reference_ts = self.latest_ts
        for stats in self.messages.values():
            stats.set_reference()

    def clear_reference(self) -> None:
        self.reference_ts = None
        for stats in self.messages.values():
            stats.clear_reference()

    def clear(self) -> None:
        self.messages.clear()
        self.trace.clear()
        self.total_frames = 0
        self.total_bits = 0
        self.t0 = None
        self.latest_ts = 0.0
        self.reference_ts = None
        self.error_frames = 0
        self.remote_frames = 0
        self.ext_frames = 0

    def ingest(self, frames: Iterable[CanFrame]) -> list[MessageKey]:
        """Procesa tramas y devuelve las claves de IDs vistos por primera vez."""
        new_keys: list[MessageKey] = []
        for frame in frames:
            if self.t0 is None:
                self.t0 = frame.timestamp
            stats = self.messages.get(frame.key)
            if stats is None:
                stats = MessageStats(frame.arbitration_id, frame.is_extended, self._history)
                if self.reference_ts is not None:
                    stats.ref_flips = [0] * len(stats.bit_flips)
                    stats.new_since_ref = True
                self.messages[frame.key] = stats
                new_keys.append(frame.key)
            stats.update(frame)
            self.trace.append(frame)
            self.total_frames += 1
            if frame.is_extended:
                self.ext_frames += 1
            self.total_bits += estimate_frame_bits(frame)
            self.latest_ts = max(self.latest_ts, frame.timestamp)
        return new_keys

    def relative(self, timestamp: float) -> float:
        return timestamp - (self.t0 or 0.0)
