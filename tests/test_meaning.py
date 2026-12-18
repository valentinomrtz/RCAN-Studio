"""Fase 3a: identificar una señal y su escala a partir de una referencia externa."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from reversecan.core.autodbc import ProposedSignal
from reversecan.core.dbc import SignalDatabase
from reversecan.core.meaning import (
    Candidate,
    candidates_from_store,
    decode_raw,
    estimate_offset,
    guess_time_column,
    rank,
    read_csv_columns,
)
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore

ROOT = Path(__file__).resolve().parents[1]


def _speed(t: np.ndarray) -> np.ndarray:
    return 18 + 10 * np.sin(t / 23) + 4 * np.sin(t / 7.3)  # m/s, siempre > 0, sin periodicidad corta


@pytest.fixture
def bus():
    rng = np.random.default_rng(2)
    t = np.arange(0, 300, 0.02)  # 50 Hz
    raw_speed = np.round(_speed(t) / 0.01).astype(np.int64)  # 16 bits Motorola en bytes 0-1
    noise = rng.integers(0, 4000, t.size)  # otra señal sin relación en bytes 2-3
    d = np.zeros((t.size, 8), dtype=np.uint8)
    d[:, 0], d[:, 1] = raw_speed >> 8, raw_speed & 0xFF
    d[:, 2], d[:, 3] = noise >> 8, noise & 0xFF
    speed = ProposedSignal(tuple(range(16)), False)
    other = ProposedSignal(tuple(range(16, 32)), False)
    return [Candidate("speed", 1, t, decode_raw(d, speed), speed), Candidate("other", 1, t, decode_raw(d, other), other)]


def test_decode_raw_signed_and_little_endian():
    d = np.array([[0xFF, 0x7F], [0x00, 0x80]], dtype=np.uint8)
    motorola = ProposedSignal(tuple(range(16)), False, True)
    assert decode_raw(d, motorola).tolist() == [-129.0, 128.0]  # 0xFF7F y 0x0080 en Motorola con signo
    intel = ProposedSignal((8, 9, 10, 11, 12, 13, 14, 15, 0, 1, 2, 3, 4, 5, 6, 7), True)
    assert decode_raw(d, intel).tolist() == [0x7FFF, 0x8000]


def test_rank_finds_signal_and_scale(bus):
    ref_t = np.arange(0, 300, 1.0)  # referencia a 1 Hz (como un GPS), mismo reloj
    matches = rank(bus, ref_t, _speed(ref_t))
    assert matches[0].candidate.label == "speed"
    assert matches[0].r > 0.99
    assert matches[0].scale == pytest.approx(0.01, rel=0.02)
    assert abs(matches[0].offset) < 0.5
    assert all(m.candidate.label != "other" for m in matches)  # |r| < 0,5: no aparece


def test_clock_offset_is_recovered(bus):
    ref_t = np.arange(0, 300, 1.0)
    shifted = ref_t + 37.4  # el registrador externo va 37,4 s adelantado
    offset, strength = estimate_offset(bus, shifted, _speed(ref_t), max_offset=120)
    assert offset == pytest.approx(37.4, abs=0.2)
    assert strength > 0.9
    m = rank(bus, shifted, _speed(ref_t), offset)[0]
    assert m.candidate.label == "speed" and m.lag == pytest.approx(37.4, abs=0.2)


def test_csv_reference(tmp_path):
    p = tmp_path / "gps.csv"
    p.write_text("Tiempo (s);Velocidad (km/h);Nota\n0,0;12,5;a\n0,5;13,0;b\n1,0;13,8;c\n", encoding="utf-8")
    cols = read_csv_columns(str(p))
    assert set(cols) == {"Tiempo (s)", "Velocidad (km/h)"}
    assert cols["Velocidad (km/h)"].tolist() == [12.5, 13.0, 13.8]
    assert guess_time_column(cols) == "Tiempo (s)"


def test_finds_simulated_speed_from_capture():
    """Extremo a extremo: captura del simulador, sin DBC; la referencia es la velocidad «real»."""
    store = MessageStore()
    clock = SimulatorClock(VehicleSimulator(seed=4), 0.0)
    for t in range(1, 91):
        store.ingest(clock.advance(float(t)))
    truth = SignalDatabase(str(ROOT / "examples" / "demo_vehicle.dbc"))
    speed_key = next(k for k in store.messages if "VehicleSpeed" in truth.signal_names(k))
    hist = list(store.messages[speed_key].history)
    ref_t = np.array([t for t, _ in hist])[::10]
    ref_y = np.array([truth.decode_numeric(speed_key, d)["VehicleSpeed"] for _, d in hist])[::10]
    matches = rank(candidates_from_store(store), ref_t, ref_y)
    assert matches and matches[0].candidate.key == speed_key and matches[0].r > 0.99


def test_fit_prefers_round_factors():
    from reversecan.core.meaning import fit_linear

    rng = np.random.default_rng(0)
    x = rng.integers(0, 20000, 5000).astype(float)
    y = 0.01 * x + rng.normal(0, 0.05, x.size)  # km/h con algo de ruido de medida
    a, b = fit_linear(x, y)
    assert a == 0.01 and b == 0.0
    y2 = x / 256 - 40 + rng.normal(0, 0.01, x.size)
    a, b = fit_linear(x, y2)
    assert a == 1 / 256 and b == pytest.approx(-40, abs=0.01)
    a, _ = fit_linear(x, 0.0137 * x)  # factor no redondo: se respeta
    assert a == pytest.approx(0.0137)
