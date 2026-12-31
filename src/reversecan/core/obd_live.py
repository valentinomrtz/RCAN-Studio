"""Lecturas OBD-II en directo con un ELM327: sondeo de PID del modo 01 y DBC para verlos como señales.

**Transmite** peticiones estándar de lectura (SAE J1979, modo 01). No borra averías ni escribe nada.
Peticiones y respuestas se entregan como tramas CAN, así que la traza, las grabaciones, la gráfica y
el diagnóstico funcionan igual que con tráfico escuchado.
"""

from __future__ import annotations

import time
import unicodedata
from collections import deque
from typing import Any

from .dbc import SignalDatabase
from .diag import OBD_PIDS
from .elm327 import Elm327Bus, Elm327Error

RESPONSE_IDS = tuple(range(0x7E8, 0x7F0))
FAST_PIDS = (0x0C, 0x0D, 0x49, 0x04)  # rpm, velocidad, pedal y carga: se leen en cada vuelta
DBC_NAME = "OBD-II.dbc"
RETRY_S = 2.0


def signal_name(pid: int) -> str:
    """Identificador DBC (ASCII) a partir del nombre del PID: ``RPM_del_motor``."""
    text = unicodedata.normalize("NFKD", OBD_PIDS[pid][0]).encode("ascii", "ignore").decode()
    return "_".join("".join(c if c.isalnum() else " " for c in text).split())


def obd_database() -> SignalDatabase:
    """DBC con los PID de ``OBD_PIDS`` multiplexados por el byte 2 de las respuestas 7E8–7EF."""
    lines = ['VERSION ""', "", "BU_: ECU"]
    for arb_id in RESPONSE_IDS:
        lines += ["", f"BO_ {arb_id} OBD_{arb_id:X}: 8 ECU", ' SG_ PID M : 23|8@0+ (1,0) [0|255] "" ECU']
        for pid, (_name, unit, size, formula) in OBD_PIDS.items():
            # Todas las fórmulas son lineales: bastan el valor en 0 y el de un paso.
            offset = formula(bytes(size))
            scale = formula(bytes(size - 1) + b"\x01") - offset
            lines.append(
                f' SG_ {signal_name(pid)} m{pid} : 31|{size * 8}@0+ ({scale:.12g},{offset:.12g}) [0|0] "{unit}" ECU'
            )
    return SignalDatabase.from_text("\n".join(lines) + "\n", DBC_NAME)


class ObdPoller:
    """Interfaz ``recv``/``shutdown`` que pregunta por los PID en vez de escuchar el bus."""

    overflows = 0

    def __init__(self, bus: Elm327Bus):
        self._bus = bus
        self._queue: deque[Any] = deque()
        self._fast: list[int] = []
        self._slow: deque[int] = deque()
        self._round: deque[int] = deque()
        self._misses = 0
        self._retry_at = 0.0
        self._setup_needed = False
        self.notices: deque[str] = deque()
        self._notified_silent = False
        self._notified_mute = False

    def recv(self, timeout: float | None = None) -> Any:
        if self._queue:
            return self._queue.popleft()
        if not self._fast and not self._slow:
            wait = self._retry_at - time.monotonic()
            if wait > 0:
                time.sleep(min(wait, 0.1 if timeout is None else timeout))
                return None
            self._discover()
        else:
            self._poll()
        return self._queue.popleft() if self._queue else None

    def _query(self, pid: int) -> list[Any]:
        """Respuestas válidas a un PID; las tramas quedan en la cola. Una pérdida puntual no es fatal."""
        try:
            sent, *replies = self._bus.obd_query(bytes([0x01, pid]), timeout=1.5)
        except Elm327Error:
            # Sin respuesta o reinicio del chip (el arranque baja la tensión): habrá que reconfigurarlo.
            self._setup_needed = True
            return []
        self._queue.append(sent)
        self._queue.extend(replies)
        # La longitud descarta respuestas a las que el enlace les haya quitado bytes (clones sin DLC visible).
        return [m for m in replies if m.data[1:3] == bytes([0x41, pid]) and m.data[0] < len(m.data)]

    def _discover(self) -> None:
        try:
            if self._setup_needed:
                self._bus.reset()
                self._setup_needed = False
        except Elm327Error:
            self._retry_at = time.monotonic() + RETRY_S
            if not self._notified_mute:
                self._notified_mute = True
                self.notices.append("El adaptador no responde: comprueba que siga enchufado y al alcance. "
                                    "Se reintenta solo.")
            return
        supported: set[int] = set()
        for base in range(0, 0xE0, 0x20):
            found: set[int] = set()
            # Se repite una vez: perder esta respuesta ocultaría todo un bloque de lecturas.
            for msg in self._query(base) or (not self._setup_needed and self._query(base)) or ():
                bits = int.from_bytes(bytes(msg.data[3:7]), "big")
                found |= {base + i + 1 for i in range(32) if bits >> (31 - i) & 1}
            supported |= found
            if base + 0x20 not in found:
                break
        pids = sorted(supported & set(OBD_PIDS))
        if not pids:
            self._setup_needed = True  # por si el chip se reinició sin avisar y perdió la configuración
            self._retry_at = time.monotonic() + RETRY_S
            if not self._notified_silent:
                self._notified_silent = True
                self.notices.append("El coche no responde a OBD-II: pon el contacto. Se reintenta solo.")
            return
        self._notified_silent = self._notified_mute = False
        self._fast = [p for p in FAST_PIDS if p in pids]
        self._slow = deque(p for p in pids if p not in FAST_PIDS)
        self._misses = 0
        self.notices.append(f"OBD-II en directo: {len(pids)} lecturas disponibles")

    def _poll(self) -> None:
        if not self._round:
            self._round.extend(self._fast)
            if self._slow:
                self._round.append(self._slow[0])
                self._slow.rotate(-1)
        self._misses = 0 if self._query(self._round.popleft()) else self._misses + 1
        if self._setup_needed or self._misses >= 6:  # contacto quitado o chip reiniciado: vuelta a empezar
            self._fast, self._slow = [], deque()
            self._round.clear()
            self._setup_needed = True

    def shutdown(self) -> None:
        self._bus.shutdown()
