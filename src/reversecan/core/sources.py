"""Fuentes de tramas: simulador, hardware vía python-can y reproducción de logs.

Cada fuente corre en su propio hilo y deposita tramas en una cola. La interfaz las recoge en
lotes con un temporizador, lo que mantiene la UI fluida aunque el bus vaya a miles de tramas/s.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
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
ELM327 = "elm327"  # driver propio (core/elm327.py); sin transmisión manual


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
    extra: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.kind = SourceKind(self.kind)  # un QComboBox lo devuelve como texto y aquí se compara con «is»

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
    stop_timeout = 2.0

    def __init__(self, config: SourceConfig):
        self.config = config
        self.frames: queue.SimpleQueue[CanFrame] = queue.SimpleQueue()
        self.events: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._abandoned = False  # stop() no pudo esperar más: el propio hilo cierra el recurso al acabar
        # Contadores escritos solo por el hilo de lectura y leídos por la UI.
        self.error_frames = 0
        self.remote_frames = 0

    @property
    def bitrate(self) -> int:
        return self.config.bitrate

    def open(self) -> None:
        """Abre el recurso (bus, fichero). Lanza excepción si no puede, para mostrarla en la interfaz."""

    def close(self) -> None:
        """Libera el recurso tras parar el hilo. Puede llamarse más de una vez."""

    def cancel(self) -> None:
        """Pide desde otro hilo que se abandone una conexión en curso."""
        self._stop.set()

    def start(self) -> None:
        self._stop.clear()
        self._abandoned = False
        self.open()
        self._thread = threading.Thread(target=self._safe_run, name=type(self).__name__, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.stop_timeout)
            if self._thread.is_alive():
                self._abandoned = True
                if not self._thread.is_alive():  # terminó justo antes de ver la marca
                    self.close()
                raise TimeoutError("El hilo de lectura no terminó; el recurso se cerrará cuando acabe")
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
        finally:
            if self._abandoned:
                self.close()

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
        self.can_transmit = not config.read_only and config.interface != ELM327
        self._tx_lock = threading.Lock()  # el Streamer y el panel de transmisión pueden enviar a la vez

    def open(self) -> None:
        if self.config.interface == ELM327:
            from .elm327 import Elm327Bus

            options = dict(self.config.extra)
            live = options.pop("obd_live", False)
            if live and self.config.read_only:
                raise PermissionError("OBD-II en directo transmite peticiones: no es compatible con «solo lectura»")
            self._bus = Elm327Bus(self.config.channel, self.config.bitrate, cancel=self._stop, **options)
            if live:
                from .obd_live import ObdPoller

                self._bus = ObdPoller(self._bus)
            elif not self._bus.listen_only_confirmed:
                self.events.put(("info", "Este ELM327 no admite la escucha silenciosa (AT CSM1): enviará ACK al bus."))
            return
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
        with self._tx_lock:
            bus, self._bus = self._bus, None
        if bus is not None:
            bus.shutdown()

    def _run(self) -> None:
        bus = self._bus
        assert bus is not None
        channel = str(self.config.channel)
        overflows, next_notice = 0, 0.0
        while not self._stop.is_set():
            msg = bus.recv(timeout=0.1)
            notices = getattr(bus, "notices", None)
            while notices and not self._stop.is_set():
                self.events.put(("info", notices.popleft()))
            seen = getattr(bus, "overflows", 0)  # solo el ELM327: su enlace no da abasto con todo el bus
            if seen > overflows and time.monotonic() >= next_notice:
                overflows, next_notice = seen, time.monotonic() + 10.0
                self.events.put(("info", f"ELM327 saturado {seen} veces: faltan tramas. Filtra por ID al conectar."))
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

        msg = can.Message(
            arbitration_id=frame.arbitration_id,
            data=frame.data,
            is_extended_id=frame.is_extended,
            is_fd=frame.is_fd,
        )
        with self._tx_lock:
            if self._bus is None:
                raise ConnectionError("La conexión está cerrada")
            self._bus.send(msg)
        self.frames.put(frame)  # eco TX para verlo en la traza


@dataclass
class ReadCounters:
    """Tramas de error y remotas descartadas al leer una grabación (y si se cortó por tamaño)."""

    error_frames: int = 0
    remote_frames: int = 0
    truncated: bool = False


def iter_recording(path: str | Path, counters: ReadCounters | None = None) -> Iterator[CanFrame]:
    """Lee cualquier grabación soportada como ``CanFrame``.

    Formatos AiM (CSV Sniffer, ``.xck``/``.xcz``, ``.mf4``) con el parser propio; el resto, con python-can.
    Las tramas de error y remotas se cuentan en ``counters`` y no se devuelven.
    """
    from . import aim_formats

    counters = counters if counters is not None else ReadCounters()
    if aim_formats.can_read(str(path)):
        yield from aim_formats.iter_aim_frames(str(path))
        return
    import can

    with can.LogReader(str(path)) as reader:
        for msg in reader:
            if msg.is_error_frame:
                counters.error_frames += 1
                continue
            if msg.is_remote_frame:
                counters.remote_frames += 1
                continue
            yield CanFrame(
                msg.timestamp,
                msg.arbitration_id,
                bytes(msg.data),
                is_extended=msg.is_extended_id,
                is_fd=msg.is_fd,
                is_rx=msg.is_rx,
                channel=str(msg.channel) if msg.channel is not None else "log",
            )


def load_recording(path: str | Path, limit: int = 5_000_000) -> tuple[list[CanFrame], ReadCounters]:
    """Carga una grabación completa en memoria (para el Streamer)."""
    counters = ReadCounters()
    frames: list[CanFrame] = []
    for frame in iter_recording(path, counters):
        frames.append(frame)
        if len(frames) >= limit:
            counters.truncated = True
            break
    return frames, counters


class LogFileSource(FrameSource):
    """Reproduce un log (.asc, .blf, .log candump, .trc, .csv, .mf4, formatos AiM...) respetando sus tiempos."""

    def open(self) -> None:
        path = Path(self.config.log_path)
        if not path.is_file():
            raise FileNotFoundError(f"No existe el fichero: {path}")

    def _run(self) -> None:
        speed = self.config.replay_speed
        first_ts: float | None = None
        wall_start = time.perf_counter()
        count = 0
        counters = ReadCounters()
        for frame in iter_recording(self.config.log_path, counters):
            if self._stop.is_set():
                return
            self.error_frames, self.remote_frames = counters.error_frames, counters.remote_frames
            if first_ts is None:
                first_ts = frame.timestamp
            if speed > 0:
                target = (frame.timestamp - first_ts) / speed
                delay = target - (time.perf_counter() - wall_start)
                if delay > 0.002 and self._stop.wait(delay):
                    return
            self.frames.put(frame)
            count += 1
            if speed <= 0 and count % 5000 == 0:
                time.sleep(0)  # cede el GIL a la UI
        self.error_frames, self.remote_frames = counters.error_frames, counters.remote_frames
        self.events.put(("finished", f"Reproducción terminada: {count} tramas"))


def create_source(config: SourceConfig) -> FrameSource:
    if config.kind is SourceKind.SIMULATOR:
        return SimulatorSource(config)
    if config.kind is SourceKind.LOGFILE:
        return LogFileSource(config)
    return HardwareSource(config)


@dataclass
class SessionMetadata:
    """Metadatos de una sesión de grabación (se guardan en el sidecar ``<fichero>.json``)."""

    started_at: str = ""
    source: str = ""
    interface: str = ""
    channel: str = ""
    bitrate: int = 0
    read_only: bool = True
    vehicle: str = ""
    project: str = ""
    comment: str = ""
    app_version: str = ""
    format: str = ""
    # Se rellenan al cerrar
    ended_at: str = ""
    frame_count: int = 0
    error_frames: int = 0
    duration_s: float = 0.0
    stop_reason: str = ""
    markers: list = field(default_factory=list)  # [{"t": s desde el inicio, "label": "M1"}]


def default_recording_name(directory: str | Path, ext: str = ".asc", now: datetime | None = None) -> str:
    """Ruta tipo ``<dir>/captura_2026-12-17_15-42-07.asc``."""
    now = now or datetime.now()
    if ext and not ext.startswith("."):
        ext = "." + ext
    return str(Path(directory) / f"captura_{now:%Y-%m-%d_%H-%M-%S}{ext}")


class Recorder:
    """Graba tramas a cualquier formato que soporte python-can (según la extensión).

    Escribe además un sidecar ``<path>.json`` con metadatos de sesión y admite condiciones de
    parada por número de tramas o por duración (tiempo de las tramas relativo a la primera).
    """

    def __init__(
        self,
        path: str,
        metadata: SessionMetadata | None = None,
        stop_after_s: float | None = None,
        stop_after_frames: int | None = None,
    ):
        import can

        import reversecan

        self.path = path
        self.count = 0
        self.error_frames = 0
        self.stop_after_s = stop_after_s
        self.stop_after_frames = stop_after_frames
        self.stop_reason = ""
        self.metadata = metadata or SessionMetadata()
        md = self.metadata
        md.started_at = md.started_at or datetime.now().isoformat(timespec="seconds")
        md.app_version = md.app_version or getattr(reversecan, "__version__", "")
        md.format = md.format or Path(path).suffix.lower()
        self._first_ts: float | None = None
        self._last_ts: float | None = None
        self._logger = can.Logger(path)
        self._write_sidecar()

    @property
    def stopped(self) -> bool:
        return bool(self.stop_reason)

    @property
    def sidecar_path(self) -> str:
        return self.path + ".json"

    def add_marker(self, timestamp: float, label: str) -> None:
        """Marca de evento del usuario («aquí pisé el freno»), guardada en el sidecar."""
        start = self._first_ts if self._first_ts is not None else timestamp
        self.metadata.markers.append({"t": round(timestamp - start, 6), "label": label})

    def note_errors(self, n: int) -> None:
        """Acumula tramas de error vistas (no se escriben en el fichero)."""
        self.error_frames += max(0, int(n))

    def write(self, frames: list[CanFrame]) -> None:
        import can

        if self._logger is None or self.stopped:
            return
        for f in frames:
            if self.stop_after_frames is not None and self.count >= self.stop_after_frames:
                self.stop_reason = "frames"
                break
            if self._first_ts is None:
                self._first_ts = f.timestamp
            if self.stop_after_s is not None and f.timestamp - self._first_ts > self.stop_after_s:
                self.stop_reason = "time"
                break
            if f.is_fd and self.metadata.format == ".trc":  # python-can las descartaría sin avisar
                raise ValueError("El formato TRC no admite CAN FD: graba en .asc o .blf")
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
            self.count += 1
            self._last_ts = f.timestamp
        if not self.stopped and self.stop_after_frames is not None and self.count >= self.stop_after_frames:
            self.stop_reason = "frames"

    def _write_sidecar(self) -> None:
        md = self.metadata
        md.frame_count = self.count
        md.error_frames = self.error_frames
        if self._first_ts is not None and self._last_ts is not None:
            md.duration_s = round(self._last_ts - self._first_ts, 6)
        try:
            with open(self.sidecar_path, "w", encoding="utf-8") as fh:
                json.dump(asdict(md), fh, indent=2, ensure_ascii=False)
        except OSError:
            pass  # el sidecar es accesorio: nunca debe romper la grabación

    def close(self) -> None:
        logger, self._logger = self._logger, None
        if logger is not None:
            logger.stop()
            self.metadata.ended_at = datetime.now().isoformat(timespec="seconds")
            self.metadata.stop_reason = self.stop_reason or "manual"
            self._write_sidecar()
