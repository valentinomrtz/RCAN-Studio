"""Adaptadores ELM327 (Bluetooth, USB o WiFi) como fuente CAN de solo escucha.

Referencia: hoja de datos ELM327DSL de Elm Electronics. Se usa ``AT MA`` (Monitor All) sin formato OBD:
cabeceras y DLC visibles, sin espacios. Cada línea recibida es una trama: ``<ID><DLC><datos>``.

Límites que conviene tener presentes:

- **Caudal.** El chip envía texto por un puerto serie interno, a menudo a 38 400 baudios: unas 180
  tramas/s, frente a las 1000-3000 de un bus de coche. Al llenarse su búfer (512 bytes) escribe
  ``BUFFER FULL`` y deja de escuchar; aquí se reanuda, pero hay huecos. Filtrar por ID los evita.
- **Tiempos.** No hay marca de tiempo de hardware: es la hora de llegada al PC, con la latencia del
  Bluetooth. Ciclos, jitter, carga del bus y mapa de ECUs no son fiables.
- **Escucha.** ``AT CSM1`` (sin ACK) existe desde la v1.4b; un clon puede aceptarlo y no cumplirlo.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

PROMPT = b">"
PROTOCOLS = {(500_000, False): "6", (500_000, True): "7", (250_000, False): "8", (250_000, True): "9"}
# Mensajes del chip que indican un problema de recepción en el bus (no una trama).
_ERROR_TEXTS = ("CANERROR", "BUSERROR", "DATAERROR", "RXERROR", "FBERROR")
_RESET_TEXTS = ("ELM327", "LVRESET", "LPALERT", "ERR94")
_HEX = re.compile(r"[0-9A-F]+\Z")
_MAX_REJECTED = 3  # «?» seguidos a AT MA que se toleran si antes se han recibido tramas


class Elm327Error(ConnectionError):
    """El adaptador no responde como un ELM327 o ha perdido su configuración."""


@dataclass(frozen=True)
class SerialPort:
    device: str
    description: str
    incoming: bool = False  # COM «entrante» de Windows: no sirve para conectar con el adaptador


def parse_ids(text: str) -> list[int]:
    """``"138, 139 7E8"`` → IDs. Lanza ``ValueError`` si alguno no es hexadecimal o se sale de rango."""
    ids = []
    for token in text.replace(",", " ").split():
        try:
            value = int(token, 16)
        except ValueError:
            raise ValueError(f"ID no válido: {token}") from None
        if not 0 <= value <= 0x1FFFFFFF:
            raise ValueError(f"ID fuera de rango: {token}")
        ids.append(value)
    return ids


def filter_and_mask(ids: list[int], extended: bool) -> tuple[int, int]:
    """Filtro y máscara más estrictos que dejan pasar todos los ``ids`` (el resto se descarta en el PC)."""
    mask = 0x1FFFFFFF if extended else 0x7FF
    for value in ids:
        mask &= ~(value ^ ids[0])
    return ids[0] & mask, mask


def parse_line(line: str, with_dlc: bool = True) -> tuple[int, bool, bytes] | None:
    """Traduce una línea de ``AT MA`` a ``(id, extendido, datos)``; ``None`` si no es una trama íntegra.

    La paridad de la longitud distingue 11 bits (3 cifras de ID) de 29 bits (8 cifras). Con el DLC visible
    se rechazan además las líneas a las que el enlace les haya perdido caracteres.
    """
    text = line.replace(" ", "").upper()
    if not _HEX.match(text):
        return None
    extended = (len(text) % 2 == 1) == with_dlc
    id_len = 8 if extended else 3
    body = text[id_len:]
    if with_dlc:
        if not body or int(body[0], 16) != (len(body) - 1) // 2:
            return None
        body = body[1:]
    if len(text) < id_len or len(body) > 16:
        return None
    arb_id = int(text[:id_len], 16)
    if arb_id > (0x1FFFFFFF if extended else 0x7FF):
        return None
    return arb_id, extended, bytes.fromhex(body)


class Elm327Bus:
    """Interfaz mínima tipo ``can.Bus`` sobre un ELM327. Solo transmite si se llama a ``obd_query``."""

    def __init__(
        self,
        channel: str,
        bitrate: int = 500_000,
        ids: str = "",
        extended: bool | str = False,
        baudrate: int = 38_400,
        port: Any = None,
        cancel: threading.Event | None = None,
    ):
        self.channel = channel
        self.bitrate = bitrate
        self.ids = parse_ids(ids)
        long_ids = [i > 0x7FF for i in self.ids]
        if any(long_ids) and not all(long_ids) and not extended:
            raise ValueError("No se pueden mezclar IDs de 11 y 29 bits en el filtro")
        self.extended = bool(extended) or any(long_ids)
        if bitrate not in (125_000, 250_000, 500_000):
            raise ValueError("El ELM327 no llega a esa velocidad: admite 125, 250 y 500 kbit/s")
        self.overflows = 0  # veces que el búfer del chip se llenó (hay un hueco en cada una)
        self.bad_lines = 0  # líneas incompletas o ilegibles descartadas
        self.unsupported: list[str] = []  # comandos opcionales que el chip no reconoce
        self.version = ""
        self._buffer = b""
        self._lines: deque[str] = deque()
        self._messages: deque[Any] = deque()
        self._last_ts = 0.0
        self._with_dlc = True
        self._monitoring = False
        self._restart_at: float | None = None
        self._overflowed = False  # BUFFER FULL recibido y a la espera del «>»
        self._seen_frames = False
        self._rejected = 0
        self._echoed = False  # la última respuesta repetía el comando
        self._echoes = False  # el chip repite los comandos aun con ATE0
        self._cancel = cancel or threading.Event()  # activado desde otro hilo: abandona las esperas
        # Tarda segundos la primera vez: aquí y no al llegar la primera trama, con el puerto ya abierto.
        import can  # noqa: F401

        if port is None:
            import serial

            # serial_for_url admite también "socket://192.168.0.10:35000" (adaptadores WiFi).
            port = serial.serial_for_url(channel, baudrate=baudrate, timeout=0.05, write_timeout=3)
        self._port = port
        try:
            self._setup()
        except BaseException:
            self._port.close()
            raise

    # ------------------------------------------------------------------ comandos
    def command(self, text: str, timeout: float = 2.0) -> str:
        """Envía un comando y devuelve la respuesta (sin el indicador ``>``)."""
        if self._monitoring:
            self.stop_monitor()
        self._port.reset_input_buffer()
        self._port.write(text.encode("ascii") + b"\r")
        reply = self._read_until_prompt(timeout)
        if reply is None:
            raise Elm327Error(f"El adaptador no responde a {text}")
        lines = [ln.strip() for ln in reply.replace("\n", "\r").split("\r")]
        self._echoed = text in lines
        return "\n".join(ln for ln in lines if ln and ln != text)

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Elm327Error("Conexión cancelada")

    def _read_until_prompt(self, timeout: float, cancellable: bool = True) -> str | None:
        data = b""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancellable:
                self._check_cancel()
            data += self._port.read(max(1, self._port.in_waiting))
            if PROMPT in data:
                return data.split(PROMPT)[0].replace(b"\0", b"").decode("ascii", "replace")
        return None

    def _drain_until_quiet(self, quiet: float = 0.4, limit: float = 3.0) -> None:
        """Descarta respuestas atrasadas (latencia Bluetooth) para no confundirlas con las siguientes."""
        end = time.monotonic() + limit
        last = time.monotonic()
        while time.monotonic() < min(end, last + quiet):
            self._check_cancel()
            if self._port.read(max(1, self._port.in_waiting)):
                last = time.monotonic()

    def _optional(self, text: str) -> bool:
        ok = "OK" in self.command(text)
        if not ok:
            self.unsupported.append(text)
        return ok

    def _required(self, text: str) -> None:
        reply = self.command(text)
        if "OK" not in reply:
            raise Elm327Error(f"El adaptador no admite {text} (respuesta: {reply or 'vacía'})")

    def reset(self) -> None:
        """Vuelve a configurar el chip (p. ej. si se reinició por una caída de tensión al arrancar)."""
        self._monitoring = False
        self.unsupported.clear()
        self._setup()

    def _setup(self) -> None:
        # Si estaba monitorizando de una sesión anterior, el primer carácter solo lo interrumpe.
        self._port.write(b" ")
        self._drain_until_quiet()
        self.version = self.command("ATZ", timeout=5.0).split("\n")[-1]
        self._drain_until_quiet()
        if "ELM" not in self.version.upper():
            self.version = self.command("ATI").split("\n")[-1]
            if "ELM" not in self.version.upper():
                raise Elm327Error(f"El dispositivo no se identifica como ELM327 (respuesta: {self.version!r})")
        self._required("ATE0")
        self._optional("ATM0")  # no guardar el protocolo en la EEPROM
        self._optional("ATL0")
        self._optional("ATS0")  # sin espacios: un tercio menos de texto
        self._required("ATH1")
        self._echoes = self._echoed  # hay clones que aceptan ATE0 y siguen repitiendo los comandos
        self._required("ATCAF0")
        self._with_dlc = self._optional("ATD1")
        self._optional("ATCSM1")
        self._select_protocol()
        self._set_filter()

    def _select_protocol(self) -> None:
        protocol = PROTOCOLS.get((self.bitrate, self.extended))
        if protocol is None:
            # Protocolo B a medida: 11 y 29 bits, DLC variable, sin formato; divisor = 500 / kbit/s.
            self._required(f"ATPBE0{500_000 // self.bitrate:02X}")
            protocol = "B"
        self._required(f"ATTP{protocol}")

    def _set_filter(self) -> None:
        if not self.ids:
            return
        value, mask = filter_and_mask(self.ids, self.extended)
        width = 8 if self.extended else 3
        self._required(f"ATCF{value:0{width}X}")
        self._required(f"ATCM{mask:0{width}X}")

    # ------------------------------------------------------------------ escucha
    @property
    def listen_only_confirmed(self) -> bool:
        """El chip acepta ``AT CSM1``. En un clon no es garantía de que no envíe ACK."""
        return "ATCSM1" not in self.unsupported

    def start_monitor(self) -> None:
        self._buffer = b""
        self._port.reset_input_buffer()
        self._port.write(b"ATMA\r")
        self._monitoring = True
        self._restart_at = None
        self._overflowed = False

    def stop_monitor(self) -> None:
        # Un espacio y no un retorno: con el chip ya parado, <CR> repetiría el último comando.
        self._monitoring = False
        self._port.write(b" ")
        self._read_until_prompt(1.0, cancellable=False)

    def recv(self, timeout: float | None = None) -> Any:
        """Siguiente trama como ``can.Message`` o ``None`` si vence ``timeout``."""
        if not self._monitoring:
            self.start_monitor()
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self._messages:
            if self._restart_at is not None and time.monotonic() >= self._restart_at:
                self._restart_at = None
                self._overflowed = False
                self._port.write(b"ATMA\r")
            data = self._port.read(max(1, self._port.in_waiting))
            if data:
                self._feed(data)
            if not self._messages and deadline is not None and time.monotonic() >= deadline:
                return None
        return self._messages.popleft()

    def _feed(self, data: bytes) -> None:
        self._buffer += data.replace(b"\0", b"").replace(b"\n", b"\r")
        while True:
            cut = min((i for i in (self._buffer.find(b"\r"), self._buffer.find(PROMPT)) if i >= 0), default=-1)
            if cut < 0:
                return
            line, sep = self._buffer[:cut], self._buffer[cut : cut + 1]
            self._buffer = self._buffer[cut + 1 :]
            if self._handle_line(line.decode("ascii", "replace").strip()):
                # Hay que esperar al «>»: si se escribe antes, el chip lo toma por una interrupción.
                self._overflowed = True
                self._restart_at = time.monotonic() + 1.0  # por si el «>» se pierde
            if sep == PROMPT:
                # Tras saturarse, cuanto antes; en una parada por error, sin prisa para no hacer un bucle.
                self._restart_at = time.monotonic() + (0.0 if self._overflowed else 0.2)

    def _handle_line(self, line: str) -> bool:
        """Procesa una línea; devuelve ``True`` si anuncia que el búfer se ha llenado."""
        text = line.replace(" ", "").upper()
        if not text or text in ("ATMA", "STOPPED", "SEARCHING..."):
            return False
        if "BUFFERFULL" in text:
            self.overflows += 1
            return True
        if any(t in text for t in _RESET_TEXTS):
            raise Elm327Error(f"El adaptador se ha reiniciado ({line}): revisa la alimentación y vuelve a conectar")
        if text == "?":
            self._rejected += 1
            if self._seen_frames and self._rejected < _MAX_REJECTED:
                return False  # ya había funcionado: comando dañado por el camino, se repite
            raise Elm327Error("El adaptador no admite AT MA (monitorización): no sirve para leer el bus")
        if any(t in text for t in _ERROR_TEXTS):
            self._push(is_error_frame=True)
            return False
        if text.endswith("RTR"):
            self._push(is_remote_frame=True)
            return False
        frame = parse_line(text, self._with_dlc)
        if frame is None:
            self.bad_lines += 1
            return False
        self._seen_frames, self._rejected = True, 0
        arb_id, extended, payload = frame
        if not self.ids or arb_id in self.ids:
            self._push(arbitration_id=arb_id, is_extended_id=extended, data=payload)
        return False

    def _push(self, **fields: Any) -> None:
        import can

        # Las tramas llegan a ráfagas: se mantiene al menos el orden con marcas crecientes.
        self._last_ts = max(time.time(), self._last_ts + 1e-4)
        self._messages.append(can.Message(timestamp=self._last_ts, channel=self.channel, **fields))

    # ------------------------------------------------------------------ OBD-II
    def obd_query(self, payload: bytes, timeout: float = 3.0) -> list[Any]:
        """Petición OBD-II de lectura (p. ej. ``01 0C``) y sus respuestas, como tramas CAN.

        **Transmite** en el bus (ID funcional 7DF / 18DB33F1). Solo admite lecturas del modo 01 de un PID;
        en la aplicación solo la usa el modo «OBD-II en directo» (``obd_live.py``).

        Si el chip se reinicia pierde ``AT CAF0`` y pondría él la longitud: «02 01 0C» saldría como una
        petición del modo 02. Por eso se busca antes el aviso de reinicio y después el eco, que vuelve a
        estar activo.
        """
        import can

        if len(payload) != 2 or payload[0] != 0x01:
            raise ValueError("Solo se admiten lecturas OBD-II del modo 01")
        self._check_cancel()
        waiting = self._port.in_waiting
        if waiting:
            self._check_reset(self._port.read(waiting).decode("ascii", "replace"))
        raw = bytes([len(payload)]) + payload
        sent = can.Message(
            timestamp=time.time(), arbitration_id=0x18DB33F1 if self.extended else 0x7DF,
            is_extended_id=self.extended, data=raw.ljust(8, b"\0"), is_rx=False, channel=self.channel,
        )
        reply = self.command(raw.hex().upper(), timeout)
        self._check_reset(reply)
        if self._echoed and not self._echoes:
            raise Elm327Error("El adaptador se ha reiniciado y ha perdido su configuración")
        out = [sent]
        for line in reply.split("\n"):
            frame = parse_line(line, self._with_dlc)
            if frame is not None:
                self._last_ts = max(time.time(), self._last_ts + 1e-4)
                out.append(can.Message(timestamp=self._last_ts, arbitration_id=frame[0], is_extended_id=frame[1],
                                       data=frame[2], channel=self.channel))
        return out

    @staticmethod
    def _check_reset(text: str) -> None:
        if any(t in text.replace(" ", "").upper() for t in _RESET_TEXTS):
            raise Elm327Error("El adaptador se ha reiniciado")

    def shutdown(self) -> None:
        try:
            if self._monitoring:
                self.stop_monitor()
        except OSError:
            pass  # enlace ya caído (SerialException es OSError): solo queda cerrar el puerto
        finally:
            self._port.close()


# ---------------------------------------------------------------------- puertos
def _bluetooth_name(address: str) -> str:
    """Nombre con el que Windows emparejó el dispositivo (los COM de Bluetooth no lo muestran)."""
    try:
        import winreg

        path = rf"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices\{address.lower()}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            return bytes(winreg.QueryValueEx(key, "Name")[0]).rstrip(b"\0").decode("utf-8", "replace")
    except (ImportError, OSError):
        return ""


def list_serial_ports() -> list[SerialPort]:
    """Puertos serie con el nombre del dispositivo Bluetooth que hay detrás."""
    from serial.tools import list_ports

    ports = []
    for p in list_ports.comports():
        match = re.search(r"BTHENUM.*&([0-9A-F]{12})_", p.hwid or "", re.IGNORECASE)
        if match is None:
            ports.append(SerialPort(p.device, p.description or ""))
        elif int(match[1], 16) == 0:
            ports.append(SerialPort(p.device, "Bluetooth entrante (no sirve para el adaptador)", incoming=True))
        else:
            ports.append(SerialPort(p.device, _bluetooth_name(match[1]) or f"Bluetooth {match[1]}"))
    return sorted(ports, key=lambda s: (s.incoming, s.device))
