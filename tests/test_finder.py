"""Pruebas del buscador de señales (comparar estados, rango y correlación)."""

from __future__ import annotations

import random
import time

import numpy as np
import pytest

from reversecan.core.finder import compare_states, correlate, find_in_range, refine
from reversecan.core.frame import CanFrame
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore

A = (0.0, 9.99)
B = (10.0, 19.99)


def _store(builders: dict[int, callable], n: int = 200, dt: float = 0.1) -> MessageStore:
    """builders: id -> f(i, t) -> bytes (o None para omitir la trama)."""
    store = MessageStore()
    frames = []
    for i in range(n):
        t = i * dt
        for arb, fn in builders.items():
            data = fn(i, t)
            if data is not None:
                frames.append(CanFrame(t, arb, data))
    store.ingest(frames)
    return store


def _bit_flag(i, t):
    return bytes([0, 0x08 if t >= 10 else 0, 0, 0])


def _ramp(i, t):
    return bytes([0, 0, 200 if t >= 10 else 20, 0])


def _counter(i, t):
    return bytes([i % 256, 5, 0, 0])


def test_bit_flip_is_top_candidate():
    store = _store({0x100: _bit_flag, 0x200: lambda i, t: b"\x01\x02"})
    cands = compare_states(store, A, B)
    top = cands[0]
    assert (top.key, top.kind, top.byte_index, top.bit) == ((0x100, False), "bit", 1, 3)
    assert top.score == 1.0
    assert top.description == "B1 bit 3: 0 → 1"
    assert all(c.key != (0x200, False) for c in cands)


def test_analog_byte_candidate():
    store = _store({0x110: _ramp})
    cands = compare_states(store, A, B)
    byte = [c for c in cands if c.kind == "byte"]
    assert len(byte) == 1 and byte[0].byte_index == 2
    assert byte[0].mean_a == 20 and byte[0].mean_b == 200 and byte[0].score > 0.9
    assert not any(c.kind.startswith("u16") and c.byte_index in (2,) for c in cands)


def test_noisy_analog_increases():
    rng = random.Random(1)
    store = _store({0x120: lambda i, t: bytes([int(rng.gauss(150 if t >= 10 else 50, 5)) & 0xFF, 7])})
    cands = compare_states(store, A, B)
    byte = [c for c in cands if c.kind == "byte"]
    assert byte and byte[0].byte_index == 0 and byte[0].mean_b > byte[0].mean_a > 0
    assert all(c.byte_index != 1 for c in cands)


def test_counter_is_excluded():
    store = _store({0x130: _counter})
    assert compare_states(store, A, B) == []


def test_new_id_only_in_b():
    store = _store({0x100: lambda i, t: b"\x01", 0x300: lambda i, t: b"\x09" if t >= 10 else None})
    cands = compare_states(store, A, B)
    ids = [c for c in cands if c.kind == "id"]
    assert len(ids) == 1 and ids[0].key == (0x300, False) and ids[0].score == 0.9


def test_u16_word_kept_when_bytes_do_not_explain():
    # La palabra LE crece con el byte alto: el byte 1 ya lo explica, no debe duplicarse como u16.
    store = _store({0x140: lambda i, t: bytes([0, 4 if t >= 10 else 1])})
    cands = compare_states(store, A, B)
    assert any(c.kind == "byte" and c.byte_index == 1 for c in cands)
    assert not any(c.kind.startswith("u16") for c in cands)


def test_empty_windows_and_min_frames():
    store = _store({0x100: _bit_flag})
    assert compare_states(store, (100.0, 200.0), (300.0, 400.0)) == []
    assert compare_states(MessageStore(), A, B) == []
    assert compare_states(store, A, B, min_frames=10_000) == []


def test_limit():
    store = _store({0x100 + i: _bit_flag for i in range(10)})
    assert len(compare_states(store, A, B, limit=3)) == 3


def test_variable_dlc_is_padded():
    store = _store({0x150: lambda i, t: (b"\x00\x00" if i % 2 else b"\x00\x00\x00\x00") if t < 10 else b"\x00\x01"})
    compare_states(store, A, B)  # no debe lanzar


# ---------------------------------------------------------------------- rango
def test_range_search_and_refine_to_single_hit():
    def sig(i, t):
        return bytes([50 if t < 5 else 80, 50, 3])

    store = _store({0x100: sig, 0x200: lambda i, t: bytes([50, 10, 3])}, n=100)
    first = find_in_range(store, 50, 50, fields=("byte",), at=1.0)
    assert {(h.key[0], h.byte_index) for h in first} == {(0x100, 0), (0x100, 1), (0x200, 0)}
    second = refine(first, store, 80, 80, at=8.0)
    assert [(h.key[0], h.byte_index, h.value) for h in second] == [(0x100, 0, 80)]


def test_range_search_latest_and_words():
    store = _store({0x100: lambda i, t: bytes([0x34, 0x12])}, n=10)
    hits = find_in_range(store, 0x1234, 0x1234)
    assert [(h.field, h.byte_index) for h in hits] == [("u16le", 0)]
    assert [(h.field) for h in find_in_range(store, 0x3412, 0x3412)] == ["u16be"]
    assert find_in_range(store, 0, 255, at=-5.0) == []
    assert refine(hits, MessageStore(), 0, 65535) == []


# ---------------------------------------------------------------------- correlación
def test_correlate_positive_negative_and_constants():
    ref_t = np.arange(0, 20, 0.1)
    ref_y = 10 + 3 * np.sin(ref_t) + ref_t
    store = _store(
        {
            0x100: lambda i, t: bytes([int(ref_y[i] * 2) & 0xFF, 7, 255 - (int(ref_y[i] * 2) & 0xFF)]),
        },
        n=200,
    )
    res = correlate(store, ref_t, ref_y)
    by = {(c.field, c.byte_index): c.r for c in res}
    assert by[("byte", 0)] > 0.99
    assert by[("byte", 2)] < -0.99
    assert ("byte", 1) not in by  # constante
    assert abs(res[0].r) >= abs(res[-1].r)
    assert correlate(store, ref_t, np.ones_like(ref_t)) == []
    assert correlate(store, [], []) == []


def test_correlate_u16_signal():
    ref_t = np.arange(0, 20, 0.1)
    ref_y = np.sin(ref_t / 3) * 100
    store = _store({0x100: lambda i, t: int(ref_y[i] * 10 + 5000).to_bytes(2, "big") + b"\x00"}, n=200)
    res = correlate(store, ref_t, ref_y, fields=("u16be",))
    assert res[0].field == "u16be" and res[0].byte_index == 0 and res[0].r > 0.999


# ---------------------------------------------------------------------- simulador y rendimiento
def test_simulator_brake_pedal_found():
    start = 1000.0
    clock = SimulatorClock(VehicleSimulator(seed=3), start)
    store = MessageStore()
    store.ingest(clock.advance(start + 56.0))
    cands = compare_states(store, (start + 2, start + 18), (start + 42, start + 50), limit=200)
    brake = [c for c in cands if c.key == (0x2C1, False)]
    assert any(c.kind == "bit" and c.byte_index == 1 and c.bit == 4 for c in brake)


@pytest.mark.slow
def test_performance_100_ids():
    rng = np.random.default_rng(0)
    n = 6000
    store = MessageStore()
    frames = []
    for arb in range(100):
        raw = rng.integers(0, 256, size=(n, 8), dtype=np.uint8)
        frames.extend(CanFrame(i * 0.01, arb, raw[i].tobytes()) for i in range(n))
    store.ingest(frames)
    ref_t = np.arange(0, 60, 0.05)
    ref_y = np.sin(ref_t)
    t0 = time.perf_counter()
    compare_states(store, (0, 29.9), (30, 59.9))
    correlate(store, ref_t, ref_y)
    assert time.perf_counter() - t0 < 2.0
