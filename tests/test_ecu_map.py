"""Fase 6: mapa de ECUs por la deriva del reloj de cada unidad."""

from __future__ import annotations

import numpy as np
import pytest

from reversecan.core.ecu_map import PeriodAccumulator, estimate_from_timestamps, estimates_from_store, group
from reversecan.core.frame import CanFrame
from reversecan.core.store import MessageStore

# ECU → (deriva en ppm, [(ID, periodo nominal en s)])
ECUS = {
    "motor": (+40.0, [(0x100, 0.010), (0x101, 0.020), (0x102, 0.100)]),
    "abs": (-25.0, [(0x200, 0.010), (0x201, 0.050)]),
    "dirección": (+95.0, [(0x300, 0.020), (0x301, 1 / 30)]),  # 33,3 ms: proporción 5:3 con 20 ms
}


def _timestamps(skew_ppm, period, seconds, rng, phase, noise=0.002, pause=None):
    n = int(seconds / period)
    t = phase + np.arange(n) * period * (1 + skew_ppm * 1e-6)
    t = t + rng.normal(0, noise, n)  # ruido del registrador (marcas de tiempo por lotes, USB…)
    if pause is not None:  # el bus se para: falta un tramo
        t = t[(t < pause[0]) | (t > pause[1])]
    return np.sort(t)


def _capture(seconds=300.0, seed=0, pause=None):
    rng = np.random.default_rng(seed)
    return {arb: _timestamps(skew, period, seconds, rng, rng.uniform(0, period), pause=pause)
            for skew, ids in ECUS.values() for arb, period in ids}


def _expected():
    return sorted(sorted(arb for arb, _ in ids) for _, ids in ECUS.values())


def test_accumulator_matches_least_squares():
    rng = np.random.default_rng(1)
    t = _timestamps(+40, 0.01, 60, rng, 0.003)
    acc = PeriodAccumulator()
    for v in t:
        acc.update(float(v))
    slope = np.polyfit(np.arange(t.size), t, 1)[0]
    assert acc.period == pytest.approx(slope, rel=1e-9)
    assert acc.period / 0.01 - 1 == pytest.approx(40e-6, abs=3e-6)


def test_groups_recover_ecus_despite_noisy_timestamps():
    est = [estimate_from_timestamps(arb, t) for arb, t in _capture().items()]
    groups = group(est)
    assert sorted(sorted(g.keys) for g in groups) == _expected()
    skews = {tuple(sorted(g.keys)): g.skew_ppm for g in groups}
    assert skews[(0x100, 0x101, 0x102)] == pytest.approx(40, abs=2)


def test_pause_in_capture_does_not_break_estimation():
    est = [estimate_from_timestamps(arb, t) for arb, t in _capture(pause=(100.0, 160.0)).items()]
    assert sorted(sorted(g.keys) for g in group(est)) == _expected()


def test_store_feeds_the_map():
    cap = _capture(seconds=200.0, seed=3)
    frames = sorted((CanFrame(float(t), arb, b"\x00" * 8) for arb, ts in cap.items() for t in ts),
                    key=lambda f: f.timestamp)
    store = MessageStore()
    store.ingest(frames)
    groups = group(estimates_from_store(store))
    assert sorted(sorted(k[0] for k in g.keys) for g in groups) == _expected()
