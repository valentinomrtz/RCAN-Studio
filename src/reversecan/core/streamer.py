"""Streamer: reproduce una grabación SOBRE un bus CAN real respetando los tiempos originales.

Equivale al modo "CAN Streamer" de AiM CANKey: las tramas se transmiten al bus, no solo se
muestran en pantalla.

REGLA DE SEGURIDAD: transmitir tramas grabadas a un vehículo puede activar actuadores, forzar
estados o provocar fallos. Úsese únicamente en banco de pruebas o con el vehículo inmovilizado y
en condiciones seguras. Por eso `CanStreamer.for_source` rechaza fuentes en modo solo lectura.

Notas:
- El temporizado se programa contra un instante absoluto (`perf_counter`), nunca encadenando
  `sleep(delta)`, de modo que no se acumula deriva.
- `CanFrame` no transporta tramas de error ni remotas, por lo que nunca se envían. Las tramas
  con más de 64 bytes se rechazan (error) porque no son válidas ni en CAN FD.
"""

from __future__ import annotations

import dataclasses
import queue
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .frame import CanFrame, MessageKey
from .sources import FrameSource

_SPIN_WINDOW = 0.002  # s finales que se esperan activamente para afinar la precisión
_POLL = 0.01  # s máximos de cada espera, para que stop/pause respondan rápido


@dataclass
class StreamerConfig:
    loop: bool = False
    repetitions: int = 1  # se ignora si loop
    start_delay: float = 0.0  # s
    speed: float = 1.0  # 0 = lo más rápido posible
    only_tx: bool = False  # enviar solo las tramas marcadas Tx en la grabación
    id_filter: set[MessageKey] | None = None  # None = todas


def bus_sender(bus: object) -> Callable[[CanFrame], None]:
    """Construye un `send` para cualquier bus de python-can."""
    import can

    def _send(frame: CanFrame) -> None:
        bus.send(  # type: ignore[attr-defined]
            can.Message(
                arbitration_id=frame.arbitration_id,
                data=frame.data,
                is_extended_id=frame.is_extended,
                is_fd=frame.is_fd,
            )
        )

    return _send


class CanStreamer:
    def __init__(
        self,
        frames: Sequence[CanFrame],
        send: Callable[[CanFrame], None],
        config: StreamerConfig | None = None,
        on_sent: Callable[[CanFrame], None] | None = None,
    ):
        self.config = config or StreamerConfig()
        self._send = send
        self._on_sent = on_sent
        selected = [f for f in frames if self._accept(f)]
        too_long = next((f for f in selected if f.dlc > 64), None)
        if too_long is not None:
            raise ValueError(f"Trama 0x{too_long.arbitration_id:X} con {too_long.dlc} bytes (máximo 64)")
        self._frames = selected
        self._first_ts = selected[0].timestamp if selected else 0.0
        self.events: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0
        self._sent = 0
        self._pass = 0
        self._started_at = 0.0
        self._ended_at: float | None = None
        self._paused_total = 0.0
        self._lat_max = 0.0
        self._lat_sum = 0.0
        self._lat_n = 0

    @classmethod
    def for_source(
        cls,
        source: FrameSource,
        frames: Sequence[CanFrame],
        config: StreamerConfig | None = None,
        on_sent: Callable[[CanFrame], None] | None = None,
    ) -> CanStreamer:
        if not source.can_transmit:
            raise PermissionError("La fuente está en modo solo lectura: no se puede transmitir (streamer)")
        return cls(frames, source.send, config, on_sent)

    def _accept(self, frame: CanFrame) -> bool:
        if self.config.only_tx and frame.is_rx:
            return False
        flt = self.config.id_filter
        return flt is None or frame.key in flt

    # --- control -----------------------------------------------------------------------------
    def start(self) -> None:
        if self.running:
            raise RuntimeError("El streamer ya está en marcha")
        self._stop.clear()
        self._resume.set()
        self._sent = 0
        self._pass = 0
        self._paused_total = 0.0
        self._ended_at = None
        self._lat_max = self._lat_sum = 0.0
        self._lat_n = 0
        self._started_at = time.perf_counter()
        self._thread = threading.Thread(target=self._safe_run, name="CanStreamer", daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self._resume.clear()

    def resume(self) -> None:
        self._resume.set()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._resume.set()  # desbloquea una pausa
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                raise TimeoutError("El hilo del streamer no terminó")
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def paused(self) -> bool:
        return self.running and not self._resume.is_set()

    @property
    def progress(self) -> tuple[int, int, int, float]:
        """(enviadas en la pasada actual, total por pasada, índice de pasada, segundos transcurridos)."""
        end = self._ended_at if self._ended_at is not None else time.perf_counter()
        elapsed = max(0.0, end - self._started_at - self._paused_total) if self._started_at else 0.0
        return self._sent, len(self._frames), self._pass, elapsed

    def timing_report(self) -> dict[str, float]:
        """Retraso absoluto (ms) respecto al instante programado: máximo, medio y nº de muestras."""
        if not self._lat_n:
            return {"max_ms": 0.0, "mean_ms": 0.0, "samples": 0.0}
        return {"max_ms": self._lat_max * 1000, "mean_ms": self._lat_sum / self._lat_n * 1000,
                "samples": float(self._lat_n)}

    # --- hilo ---------------------------------------------------------------------------------
    def _safe_run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 - se informa a la UI
            self.events.put(("error", f"{type(exc).__name__}: {exc}"))
        else:
            if not self._stop.is_set():
                self.events.put(("finished", f"Streamer completado: {self._pass_total_sent} tramas enviadas"))
        finally:
            self._ended_at = time.perf_counter()

    _pass_total_sent = 0

    def _run(self) -> None:
        self._pass_total_sent = 0
        if not self._frames:
            return
        cfg = self.config
        passes = None if cfg.loop else max(1, cfg.repetitions)
        speed = cfg.speed if cfg.speed > 0 else 0.0
        if cfg.start_delay > 0:
            self._t0 = time.perf_counter()
            if not self._wait_until(lambda: self._t0 + cfg.start_delay):
                return
        idx = 0
        while passes is None or idx < passes:
            self._pass = idx
            self._sent = 0
            self._t0 = time.perf_counter()
            for frame in self._frames:
                offset = (frame.timestamp - self._first_ts) / speed if speed else 0.0
                if speed:
                    if not self._wait_until(lambda off=offset: self._t0 + off, lateness=True):
                        return
                elif not self._wait_until(lambda: 0.0):  # sin espera, pero respeta pausa y parada
                    return
                if self._stop.is_set():
                    return
                # La trama sale ahora y como Tx: así el eco en la vista no mezcla el reloj de la grabación.
                out = dataclasses.replace(frame, timestamp=time.time(), is_rx=False)
                self._send(out)
                self._sent += 1
                self._pass_total_sent += 1
                if self._on_sent is not None:
                    self._on_sent(out)
            idx += 1

    def _wait_until(self, target: Callable[[], float], lateness: bool = False) -> bool:
        """Espera al instante `target()` (recalculado por si una pausa desplaza t0). False si se paró."""
        while True:
            if self._stop.is_set():
                return False
            if not self._resume.is_set():
                p0 = time.perf_counter()
                self._resume.wait()
                dt = time.perf_counter() - p0
                self._paused_total += dt
                self._t0 += dt
                continue
            remaining = target() - time.perf_counter()
            if remaining <= 0:
                if lateness:
                    late = -remaining
                    self._lat_max = max(self._lat_max, late)
                    self._lat_sum += late
                    self._lat_n += 1
                return True
            if remaining > _SPIN_WINDOW:
                # time.sleep usa temporizador de alta resolución (Event.wait en Windows tiene ~15 ms de grano)
                time.sleep(min(remaining - _SPIN_WINDOW, _POLL))
            else:
                time.sleep(0)  # espera activa breve, cediendo el GIL a la interfaz
