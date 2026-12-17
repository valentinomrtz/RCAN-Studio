"""Detección automática de bitrate (Auto Baud) probando velocidades habituales en modo escucha.

Referencia: AiM CANKey Auto Baud (125k/250k/500k/1M). Se abre el bus a cada velocidad candidata,
se escucha una ventana corta y se cuentan tramas válidas frente a tramas de error.

Aviso: solo es seguro con interfaces con modo escucha real (``LISTEN_ONLY_INTERFACES``). Sondear
velocidades erróneas sin ese modo hace que el nodo emita error frames y active flags de error,
lo que puede perturbar el bus del vehículo.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

CANDIDATE_BITRATES = (500_000, 250_000, 125_000, 1_000_000)
"""Velocidades candidatas, las más comunes primero."""

from .sources import LISTEN_ONLY_INTERFACES, _listen_only_kwargs

MAX_ERROR_RATIO = 0.2
CLEAR_ERROR_RATIO = 0.05


class BusLike(Protocol):
    def recv(self, timeout: float | None = None) -> Any: ...

    def shutdown(self) -> None: ...


@dataclass
class RateStats:
    bitrate: int
    valid_frames: int = 0
    error_frames: int = 0
    open_error: str = ""

    @property
    def error_ratio(self) -> float:
        total = self.valid_frames + self.error_frames
        return self.error_frames / total if total else 0.0


@dataclass
class AutoBaudResult:
    bitrate: int | None
    stats: list[RateStats] = field(default_factory=list)
    cancelled: bool = False

    @property
    def summary(self) -> str:
        if self.cancelled and self.bitrate is None:
            return "Detección cancelada."
        lines = []
        for s in self.stats:
            if s.open_error:
                lines.append(f"{s.bitrate // 1000} kbit/s: no se pudo abrir ({s.open_error})")
            else:
                lines.append(f"{s.bitrate // 1000} kbit/s: {s.valid_frames} válidas, {s.error_frames} con error")
        detalle = "; ".join(lines)
        if self.bitrate is None:
            return f"No se detectó tráfico válido a ninguna velocidad probada. {detalle}"
        return f"Velocidad detectada: {self.bitrate // 1000} kbit/s. {detalle}"


def _listen_only_kwargs_for(interface: str) -> dict[str, object]:
    """Parámetros de modo escucha por interfaz: una sola fuente de verdad en sources.py."""
    return _listen_only_kwargs().get(interface, {})


def supports_autobaud(interface: str) -> bool:
    """True si la interfaz tiene modo escucha real, imprescindible para sondear sin perturbar el bus."""
    return interface in LISTEN_ONLY_INTERFACES


def make_bus_opener(interface: str, channel: str, extra: dict[str, str] | None = None) -> Callable[[int], Any]:
    """Devuelve ``open_bus(bitrate)`` que abre el bus en modo escucha."""

    def open_bus(bitrate: int) -> Any:
        import can

        kwargs: dict[str, object] = {"interface": interface, "channel": channel, "bitrate": bitrate}
        kwargs.update(_listen_only_kwargs_for(interface))
        kwargs.update(extra or {})
        return can.Bus(**kwargs)

    return open_bus


def _probe(bus: BusLike, stats: RateStats, window: float, cancel: threading.Event | None) -> None:
    deadline = time.monotonic() + window
    while True:
        if cancel is not None and cancel.is_set():
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        msg = bus.recv(timeout=min(0.05, remaining))
        if msg is None:
            continue
        if getattr(msg, "is_error_frame", False):
            stats.error_frames += 1
        elif not getattr(msg, "is_remote_frame", False):
            stats.valid_frames += 1


def _qualifies(s: RateStats, min_frames: int) -> bool:
    return s.valid_frames >= min_frames and s.error_ratio <= MAX_ERROR_RATIO


def detect_bitrate(
    open_bus: Callable[[int], BusLike],
    candidates: tuple[int, ...] | list[int] = CANDIDATE_BITRATES,
    window: float = 0.5,
    min_frames: int = 3,
    cancel: threading.Event | None = None,
) -> AutoBaudResult:
    """Prueba cada velocidad y devuelve la que recibe tramas válidas con pocos errores."""
    result = AutoBaudResult(bitrate=None)
    for rate in candidates:
        if cancel is not None and cancel.is_set():
            result.cancelled = True
            break
        stats = RateStats(rate)
        result.stats.append(stats)
        try:
            bus = open_bus(rate)
        except Exception as exc:  # noqa: BLE001 - un rate que no abre no debe abortar el resto
            stats.open_error = str(exc) or type(exc).__name__
            continue
        try:
            _probe(bus, stats, window, cancel)
        finally:
            try:
                bus.shutdown()
            except Exception:  # noqa: BLE001, S110 - el cierre es best-effort
                pass
        if _qualifies(stats, min_frames) and stats.error_ratio <= CLEAR_ERROR_RATIO:
            break  # ganador claro: no seguir sondeando
    if cancel is not None and cancel.is_set():
        result.cancelled = True
    good = [s for s in result.stats if _qualifies(s, min_frames)]
    if good:
        best = max(good, key=lambda s: s.valid_frames * (1.0 - s.error_ratio))
        # Los candidatos van por orden de probabilidad: ante empate gana el primero.
        first_clear = next((s for s in good if s.error_ratio <= CLEAR_ERROR_RATIO), None)
        result.bitrate = (first_clear or best).bitrate
    return result
