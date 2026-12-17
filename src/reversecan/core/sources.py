"""Fuentes de tramas: simulador, hardware vía python-can y reproducción de logs.

Cada fuente corre en su propio hilo y deposita tramas en una cola. La interfaz las recoge en
lotes con un temporizador, lo que mantiene la UI fluida aunque el bus vaya a miles de tramas/s.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .frame import CanFrame
from .simulator import SimulatorClock, VehicleSimulator


def _listen_only_kwargs() -> dict[str, dict[str, object]]:
    """Parámetros de modo escucha (sin ACK) por interfaz, verificados contra python-can 4.6."""
    import can

    return {
        "pcan": {"state": can.BusState.PASSIVE},
        "kvaser": {"driver_mode": False},  # DRIVER_MODE_SILENT
        "vector": {"listen_only": True},
        "slcan": {"listen_only": True},
    }


LISTEN_ONLY_INTERFACES = ("pcan", "kvaser", "vector", "slcan")


class SourceKind(str, Enum):
    SIMULATOR = "simulator"
    HARDWARE = "hardware"
    LOGFILE = "logfile"


@dataclass
class SourceConfig:
    kind: SourceKind = SourceKind.SIMULATOR
    interface: str = "pcan"
    channel: str = "PCAN_USBBUS1"
    bitrate: int = 500_000
    fd: bool = False
    data_bitrate: int = 2_000_000
    read_only: bool = True
    log_path: str = ""
    replay_speed: float = 1.0  # 0 = lo más rápido posible
    extra: dict[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        if self.kind is SourceKind.SIMULATOR:
            return "Simulador · vehículo demo"
        if self.kind is SourceKind.LOGFILE:
            speed = "máx." if self.replay_speed <= 0 else f"{self.replay_speed:g}×"
            return f"Log · {Path(self.log_path).name} ({speed})"
        return f"{self.interface} · {self.channel} · {self.bitrate // 1000} kbit/s"


class FrameSource:
    """Clase base. Las subclases implementan `_run` (en hilo) y opcionalmente `send`."""

    can_transmit = False

    def __init__(self, config: SourceConfig):
        self.config = config
        self.frames: queue.SimpleQueue[CanFrame] = queue.SimpleQueue()
        self.events: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Contadores escritos solo por el hilo de lectura y leídos por la UI.
        self.error_frames = 0
        self.remote_frames = 0

    @property
    def bitrate(self) -> int:
        return self.config.bitrate

    def open(self) -> None:
        """Abre el recurso (bus, fichero). Se llama en el hilo de UI para poder mostrar errores."""

    def close(self) -> None:
        """Libera el recurso tras parar el hilo."""

    def start(self) -> None:
        self.open()
        self._stop.clear()
        self._thread = threading.Thread(target=self._safe_run, name=type(self).__name__, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                raise TimeoutError("El hilo de lectura no terminó; el recurso no se ha cerrado")
            self._thread = None
        self.close()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def send(self, frame: CanFrame) -> None:
        raise NotImplementedError("Esta fuente no admite transmisión")

    def _safe_run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 - se informa a la UI, no se silencia
            self.events.put(("error", f"{type(exc).__name__}: {exc}"))

    def _run(self) -> None:
        raise NotImplementedError


class SimulatorSource(FrameSource):
    can_transmit = True

    def _run(self) -> None:
        clock = SimulatorClock(VehicleSimulator(), time.time())
        while not self._stop.is_set():
            for frame in clock.advance(time.time()):
                self.frames.put(frame)
            time.sleep(0.002)

    def send(self, frame: CanFrame) -> None:
        # En el simulador la transmisión se refleja en el propio flujo (eco TX).
        self.frames.put(frame)


class HardwareSource(FrameSource):
    """Cualquier interfaz soportada por python-can (PCAN, Kvaser, Vector, SLCAN, SocketCAN...)."""

    def __init__(self, config: SourceConfig):
        super().__init__(config)
        self._bus = None
        self.can_transmit = not config.read_only

    def open(self) -> None:
        import can

        kwargs: dict[str, object] = {
            "interface": self.config.interface,
            "channel": self.config.channel,
            "bitrate": self.config.bitrate,
        }
        if self.config.read_only:
            kwargs.update(_listen_only_kwargs().get(self.config.interface, {}))
        if self.config.fd:
            kwargs["fd"] = True
            kwargs["data_bitrate"] = self.config.data_bitrate
        kwargs.update(self.config.extra)
        self._bus = can.Bus(**kwargs)

    def close(self) -> None:
        if self._bus is not None:
            try:
                self._bus.shutdown()
            finally:
                self._bus = None

    def _run(self) -> None:
        bus = self._bus
        assert bus is not None
        channel = str(self.config.channel)
        while not self._stop.is_set():
            msg = bus.recv(timeout=0.1)
            if msg is None:
                continue
            if msg.is_error_frame:
                self.error_frames += 1
                continue
            if msg.is_remote_frame:
                self.remote_frames += 1
                continue
            self.frames.put(
                CanFrame(
                    msg.timestamp,
                    msg.arbitration_id,
                    bytes(msg.data),
                    is_extended=msg.is_extended_id,
                    is_fd=msg.is_fd,
                    is_rx=msg.is_rx,
                    channel=str(msg.channel) if msg.channel is not None else channel,
                )
            )

    def send(self, frame: CanFrame) -> None:
        if not self.can_transmit:
            raise PermissionError("Conexión en modo solo lectura")
        import can

        assert self._bus is not None
        self._bus.send(
            can.Message(
                arbitration_id=frame.arbitration_id,
                data=frame.data,
                is_extended_id=frame.is_extended,
                is_fd=frame.is_fd,
            )
        )
        self.frames.put(frame)  # eco TX para verlo en la traza


class LogFileSource(FrameSource):
    """Reproduce un log (.asc, .blf, .log candump, .trc, .csv, .mf4...) respetando sus tiempos."""

    def open(self) -> None:
        path = Path(self.config.log_path)
        if not path.is_file():
            raise FileNotFoundError(f"No existe el fichero: {path}")

    def _run(self) -> None:
        import can

        speed = self.config.replay_speed
        first_ts: float | None = None
        wall_start = time.perf_counter()
        count = 0
        with can.LogReader(self.config.log_path) as reader:
            for msg in reader:
                if self._stop.is_set():
                    return
                if msg.is_error_frame:
                    self.error_frames += 1
                    continue
                if msg.is_remote_frame:
                    self.remote_frames += 1
                    continue
                if first_ts is None:
                    first_ts = msg.timestamp
                if speed > 0:
                    target = (msg.timestamp - first_ts) / speed
                    delay = target - (time.perf_counter() - wall_start)
                    if delay > 0.002:
                        if self._stop.wait(delay):
                            return
                self.frames.put(
                    CanFrame(
                        msg.timestamp,
                        msg.arbitration_id,
                        bytes(msg.data),
                        is_extended=msg.is_extended_id,
                        is_fd=msg.is_fd,
                        is_rx=msg.is_rx,
                        channel=str(msg.channel) if msg.channel is not None else "log",
                    )
                )
                count += 1
                if speed <= 0 and count % 5000 == 0:
                    time.sleep(0)  # cede el GIL a la UI
        self.events.put(("finished", f"Reproducción terminada: {count} tramas"))


def create_source(config: SourceConfig) -> FrameSource:
    if config.kind is SourceKind.SIMULATOR:
        return SimulatorSource(config)
    if config.kind is SourceKind.LOGFILE:
        return LogFileSource(config)
    return HardwareSource(config)


class Recorder:
    """Graba tramas a cualquier formato que soporte python-can (según la extensión)."""

    def __init__(self, path: str):
        import can

        self.path = path
        self.count = 0
        self._logger = can.Logger(path)

    def write(self, frames: list[CanFrame]) -> None:
        import can

        for f in frames:
            self._logger.on_message_received(
                can.Message(
                    timestamp=f.timestamp,
                    arbitration_id=f.arbitration_id,
                    data=f.data,
                    is_extended_id=f.is_extended,
                    is_fd=f.is_fd,
                    is_rx=f.is_rx,
                    channel=f.channel or None,
                )
            )
        self.count += len(frames)

    def close(self) -> None:
        logger, self._logger = self._logger, None
        if logger is not None:
            logger.stop()
