"""Propuesta automática de señales (CAN-D): optimizador, contadores/checksums, almacén y DBC."""

from __future__ import annotations

import numpy as np
import pytest

from reversecan.core.autodbc import (
    BitStatistics,
    dbc_args,
    find_checksums,
    find_counters,
    propose,
    reliability,
    signal_name,
    valid_boundaries,
)
from reversecan.core.dbc import SignalDatabase
from reversecan.core.frame import CanFrame
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore


def test_valid_boundary_count_matches_paper():
    assert len(valid_boundaries(8)) == 577  # CAN-D, prop. 1
    assert valid_boundaries(1) == ((0,),)


def _synthetic(n: int = 4000, seed: int = 1) -> np.ndarray:
    """Byte 0-1: 16 bits Motorola · bytes 2-3: 12 bits Intel · byte 6: contador nibble · byte 7: checksum."""
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    be16 = (30000 + 20000 * np.sin(t / 150) + rng.normal(0, 40, n)).astype(np.uint16)
    le12 = (2000 + 1500 * np.sin(t / 90 + 1)).astype(np.uint16) & 0x0FFF
    d = np.zeros((n, 8), dtype=np.uint8)
    d[:, 0], d[:, 1] = be16 >> 8, be16 & 0xFF
    d[:, 2], d[:, 3] = le12 & 0xFF, le12 >> 8
    d[:, 6] = (t % 16).astype(np.uint8)
    d[:, 7] = (d[:, :7].astype(np.int64).sum(axis=1) + 0x11) % 256
    return d


def _stats(payloads: np.ndarray) -> BitStatistics:
    st = BitStatistics(8 * payloads.shape[1])
    for chunk in np.array_split(payloads, 7):  # por lotes, como en la app
        st.update(chunk)
    return st


def test_incremental_statistics_equal_single_batch():
    d = _synthetic(1000)
    whole = BitStatistics(64)
    whole.update(d)
    batched = _stats(d)
    assert batched.transitions == whole.transitions == 999
    assert np.array_equal(batched.co_flips, whole.co_flips)


def test_counter_and_checksum_detection():
    d = _synthetic()
    assert find_checksums(d) == [tuple(range(56, 64))]
    assert find_counters(d, set(range(56, 64))) == [tuple(range(52, 56))]


def test_proposal_recovers_synthetic_layout():
    d = _synthetic()
    found = {(s.positions, s.little_endian, s.kind) for s in propose(_stats(d), d[-2000:])}
    be16 = (tuple(range(0, 16)), False, "signal")
    assert be16 in found
    le_lsb_first = [8 * 2 + (7 - b) for b in range(8)] + [8 * 3 + (7 - b) for b in range(4)]
    assert (tuple(reversed(le_lsb_first)), True, "signal") in found or any(
        s[1] and set(s[0]) == set(le_lsb_first) for s in found
    )
    assert (tuple(range(52, 56)), False, "counter") in found
    assert (tuple(range(56, 64)), False, "checksum") in found


def test_proposals_round_trip_through_dbc():
    d = _synthetic()
    db = SignalDatabase()
    key = (0x123, False)
    for s in propose(_stats(d), d[-2000:]):
        db.add_signal(key, 8, signal_name(s), **dbc_args(s))
    layout = {name: positions for name, positions in db.signal_layout(key)}
    for s in propose(_stats(d), d[-2000:]):
        expected = {(p // 8, 7 - p % 8) for p in s.positions}
        assert set(layout[signal_name(s)]) == expected


def test_store_accumulates_whole_capture():
    store = MessageStore(history=50)  # historial corto: la estadística no depende de él
    clock = SimulatorClock(VehicleSimulator(seed=3), 0.0)
    for t in range(1, 31):
        store.ingest(clock.advance(float(t)))
    for stats in store.messages.values():
        bs = stats.bitstats
        assert bs is not None and bs.transitions == stats.count - 1
    busiest = max(store.messages.values(), key=lambda s: s.count)
    assert reliability(busiest.bitstats) in ("media", "alta")


def test_dlc_change_restarts_statistics():
    store = MessageStore()
    for i in range(300):
        store.ingest([CanFrame(i * 0.01, 0x10, bytes([i % 256, 0]))])
    store.ingest([CanFrame(3.0, 0x10, bytes([1, 2, 3]))])
    assert store.messages[(0x10, False)].bitstats.width == 24


@pytest.mark.parametrize("n_bytes", [1, 3, 64])
def test_any_payload_size(n_bytes):
    rng = np.random.default_rng(0)
    d = np.zeros((500, n_bytes), dtype=np.uint8)
    d[:, 0] = np.arange(500) % 256
    d[:, -1] = rng.integers(0, 4, 500)
    signals = propose(_stats(d), d)
    assert signals and all(0 <= p < 8 * n_bytes for s in signals for p in s.positions)
