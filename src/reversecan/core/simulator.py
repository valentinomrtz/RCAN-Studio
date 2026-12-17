"""Vehículo simulado: genera tráfico CAN realista para practicar ingeniería inversa sin hardware.

Incluye los patrones típicos que hay que aprender a reconocer: contadores rodantes, checksums
(suma y XOR), señales de 16 bits big y little endian, flags de carrocería, un ID extendido
estilo J1939 y un heartbeat estático. `examples/demo_vehicle.dbc` es la "solución".
"""

from __future__ import annotations

import math
import random
import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from .frame import CanFrame


@dataclass
class VehicleState:
    t: float = 0.0
    speed_kmh: float = 0.0
    rpm: float = 800.0
    throttle: float = 0.0
    coolant_c: float = 20.0
    gear: int = 0
    steering_deg: float = 0.0
    steering_rate: float = 0.0
    brake_bar: float = 0.0
    doors: int = 0
    trunk: bool = False
    turn_left: bool = False
    turn_right: bool = False
    headlights: int = 0
    engine_load: int = 0
    counters: dict[int, int] = field(default_factory=dict)

    def counter(self, msg_id: int, modulo: int) -> int:
        value = self.counters.get(msg_id, -1) + 1
        value %= modulo
        self.counters[msg_id] = value
        return value


GEAR_UP_KMH = (0, 15, 30, 50, 70, 95)


class VehicleSimulator:
    """Modelo físico muy simple + codificación de las tramas."""

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.s = VehicleState()
        self._door_timer = 0.0
        self._turn_timer = 0.0
        self._turn_on = 0.0
        self._turn_side = 0
        # (id, extendido, periodo s, codificador)
        self.schedule: list[tuple[int, bool, float, Callable[[], bytes]]] = [
            (0x025, False, 0.010, self._steering),
            (0x0C4, False, 0.010, self._engine),
            (0x1A0, False, 0.020, self._speed),
            (0x2C1, False, 0.020, self._brake),
            (0x3B3, False, 0.100, self._body),
            (0x18FEF100, True, 0.100, self._ccvs),
            (0x500, False, 1.000, self._heartbeat),
        ]

    # ------------------------------------------------------------------ física
    def step(self, dt: float) -> None:
        s = self.s
        s.t += dt
        t = s.t
        # Ciclo de conducción de 60 s: acelerar, crucero, frenar, parada.
        phase = t % 60.0
        if phase < 20:
            s.throttle = 35 + 25 * math.sin(phase / 3)
            target = min(120.0, phase * 6.0)
            s.brake_bar = 0.0
        elif phase < 40:
            s.throttle = 18 + 4 * math.sin(phase)
            target = 110 + 8 * math.sin(phase / 2)
            s.brake_bar = 0.0
        elif phase < 52:
            s.throttle = 0.0
            target = max(0.0, 110 - (phase - 40) * 10)
            s.brake_bar = 25 + 15 * math.sin((phase - 40) / 2)
        else:
            s.throttle = 0.0
            target = 0.0
            s.brake_bar = 8.0
        s.speed_kmh += (target - s.speed_kmh) * min(1.0, dt * 1.5)
        s.speed_kmh = max(0.0, s.speed_kmh)

        s.gear = 0
        for i, threshold in enumerate(GEAR_UP_KMH):
            if s.speed_kmh >= threshold:
                s.gear = i + 1
        if s.speed_kmh < 1:
            s.gear = 0
        ratio = (0, 3.6, 2.1, 1.4, 1.0, 0.8, 0.65)[s.gear]
        wheel_rpm = s.speed_kmh * 8.5
        target_rpm = 800 + wheel_rpm * ratio + s.throttle * 10
        s.rpm += (target_rpm - s.rpm) * min(1.0, dt * 4)
        s.coolant_c = min(90.0, s.coolant_c + dt * 0.8)
        s.engine_load = int(max(0, min(255, s.throttle * 2.2 + self.rng.randint(0, 3))))

        prev = s.steering_deg
        s.steering_deg = 90 * math.sin(t / 4) + 30 * math.sin(t / 1.3)
        s.steering_rate = (s.steering_deg - prev) / dt if dt else 0.0

        # Puertas: se abren de vez en cuando con el coche parado.
        self._door_timer -= dt
        if self._door_timer <= 0:
            self._door_timer = self.rng.uniform(4, 9)
            s.doors = (1 << self.rng.randint(0, 3)) if s.speed_kmh < 1 else 0
            s.trunk = s.speed_kmh < 1 and self.rng.random() < 0.3

        # Intermitentes: ráfagas de 4 s a 1,5 Hz.
        self._turn_timer -= dt
        if self._turn_timer <= 0:
            self._turn_timer = self.rng.uniform(6, 12)
            self._turn_side = self.rng.choice((0, 1, 2))
            self._turn_on = 4.0
        self._turn_on -= dt
        blinking = self._turn_on > 0 and (t * 3) % 2 < 1
        s.turn_left = self._turn_side == 1 and blinking
        s.turn_right = self._turn_side == 2 and blinking
        s.headlights = 2 if (t % 120) > 60 else 0

    # ------------------------------------------------------------ codificación
    def _engine(self) -> bytes:
        s = self.s
        raw_rpm = int(max(0, min(65535, s.rpm / 0.25)))
        d = bytearray(8)
        d[0:2] = struct.pack(">H", raw_rpm)
        d[2] = int(min(255, s.throttle / 0.4))
        d[3] = int(s.coolant_c + 40) & 0xFF
        d[4] = s.engine_load  # sin documentar en el DBC: a descubrir
        d[5] = 0x00
        d[6] = s.counter(0x0C4, 16)
        d[7] = sum(d[0:7]) & 0xFF
        return bytes(d)

    def _speed(self) -> bytes:
        s = self.s
        d = bytearray(8)
        d[0:2] = struct.pack("<H", int(s.speed_kmh / 0.01))
        d[2] = s.gear & 0x0F
        d[7] = s.counter(0x1A0, 256)
        return bytes(d)

    def _steering(self) -> bytes:
        s = self.s
        d = bytearray(8)
        d[0:2] = struct.pack(">h", int(round(s.steering_deg / 0.1)))
        d[2:4] = struct.pack(">h", int(max(-32768, min(32767, s.steering_rate))))
        d[6] = s.counter(0x025, 256)
        x = 0
        for b in d[0:7]:
            x ^= b
        d[7] = x
        return bytes(d)

    def _brake(self) -> bytes:
        s = self.s
        raw = int(min(4095, s.brake_bar / 0.1))
        pedal = 1 if s.brake_bar > 0.5 else 0
        word = raw | (pedal << 12)
        d = bytearray(4)
        d[0:2] = struct.pack("<H", word)
        d[3] = s.counter(0x2C1, 16)
        return bytes(d)

    def _body(self) -> bytes:
        s = self.s
        d = bytearray(8)
        d[0] = (s.doors & 0x0F) | (0x10 if s.trunk else 0)
        d[1] = (1 if s.turn_left else 0) | (2 if s.turn_right else 0) | ((s.headlights & 0x3) << 4)
        d[7] = 0x80
        return bytes(d)

    def _ccvs(self) -> bytes:
        raw = int(min(0xFAFF, self.s.speed_kmh / 0.00390625))
        return bytes([0xF3]) + struct.pack("<H", raw) + bytes([0xFF] * 5)

    def _heartbeat(self) -> bytes:
        return b"\x01\x00\xa5\x5a"


class SimulatorClock:
    """Programa las tramas del simulador según sus periodos y devuelve las que vencen."""

    def __init__(self, simulator: VehicleSimulator, start_time: float):
        self.sim = simulator
        self.now = start_time
        self._due = [start_time + i * 0.0013 for i in range(len(simulator.schedule))]

    def advance(self, until: float) -> list[CanFrame]:
        frames: list[CanFrame] = []
        while True:
            idx = min(range(len(self._due)), key=self._due.__getitem__)
            due = self._due[idx]
            if due > until:
                break
            self.sim.step(max(0.0, due - self.now))
            self.now = due
            arb_id, ext, period, encode = self.sim.schedule[idx]
            frames.append(CanFrame(due, arb_id, encode(), is_extended=ext, channel="sim"))
            jitter = self.sim.rng.uniform(-0.03, 0.03) * period
            self._due[idx] = due + period + jitter
        return frames
