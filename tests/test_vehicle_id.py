"""Fase 4: catálogo opendbc, carga tolerante de DBC y reconocimiento del vehículo."""

from __future__ import annotations

import numpy as np
import pytest

from reversecan.core.dbc import SignalDatabase, load_dbc_text, sanitize_dbc
from reversecan.core.frame import CanFrame
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore
from reversecan.core.vehicle_id import (
    _counter_bits,
    dbc_text,
    family,
    identify,
    is_match,
    load_catalog,
    observations_from_store,
    verdict,
)

ODD_DBC = """VERSION ""
BS_:
BU_: XXX
BO_ 13274 LKAS_HUD: 8 XXX
 SG_ GAIN : 7|8@0+ (.25,-.5) [0|63] "" XXX
BO_ 1275 2017_5: 8 XXX
 SG_ 0_COUNTER : 35|4@0+ (1,0) [0|15] "" XXX
CM_ SG_ 13274 GAIN "ganancia";
VAL_ 1275 0_COUNTER 0 "cero" ;
"""


def test_sanitize_fixes_opendbc_quirks():
    text = sanitize_dbc(ODD_DBC)
    assert f"BO_ {13274 | 0x80000000} LKAS_HUD" in text
    assert "(0.25,-0.5)" in text
    assert "_2017_5" in text and "SG_ _0_COUNTER" in text and "VAL_ 1275 _0_COUNTER" in text
    db = load_dbc_text(ODD_DBC)
    msg = db.get_message_by_name("LKAS_HUD")
    assert msg.is_extended_frame and msg.frame_id == 13274
    assert msg.signals[0].scale == 0.25


def test_catalog_is_complete_and_loadable():
    source, catalog = load_catalog()
    assert "opendbc" in source and len(catalog) >= 80
    for name in ("toyota_nodsu_pt.dbc", "honda_civic_touring_2016_can.dbc", "acura_rdx_2020_can.dbc"):
        db = SignalDatabase.from_text(dbc_text(name), name)
        assert len(db) == len(catalog[name][1]) and db.path is None


@pytest.mark.parametrize(("start", "length", "le", "expected"), [
    (61, 2, False, [8 * 7 + (7 - 5), 8 * 7 + (7 - 4)]),  # Motorola: byte 7, bits 5-4 (COUNTER de Honda)
    (52, 4, True, [8 * 6 + (7 - 7), 8 * 6 + (7 - 6), 8 * 6 + (7 - 5), 8 * 6 + (7 - 4)]),  # Intel: byte 6, bits 7-4
])
def test_counter_bit_positions(start, length, le, expected):
    assert _counter_bits(start, length, le) == expected  # MSB-first, de MSB a LSB


def _store_from_catalog(name: str, seconds: int = 20, seed: int = 0) -> MessageStore:
    """Tráfico sintético con los IDs y longitudes del DBC; cambian solo bits de señales y los contadores avanzan."""
    _, catalog = load_catalog()
    rng = np.random.default_rng(seed)
    store = MessageStore()
    msgs = [(k, m) for k, m in catalog[name][1].items() if 1 <= m.length <= 8][:40]
    frames = []
    for n in range(seconds * 10):
        for (arb, ext), m in msgs:
            mask = m.bits.to_bytes(8, "little")[: m.length]
            data = bytearray(int(b) & mk for b, mk in zip(rng.integers(0, 256, m.length), mask, strict=True))
            if m.counter is not None:
                for i, p in enumerate(reversed(_counter_bits(*m.counter))):  # LSB primero
                    byte, bit = p // 8, 7 - p % 8
                    if byte < m.length:
                        data[byte] = (data[byte] & ~(1 << bit)) | (((n >> i) & 1) << bit)
            frames.append(CanFrame(n * 0.1, arb, bytes(data), is_extended=ext))
    store.ingest(frames)
    return store


def test_identifies_brand_from_catalog_traffic():
    store = _store_from_catalog("honda_civic_touring_2016_can.dbc")
    matches = identify(observations_from_store(store))
    assert is_match(matches)
    assert family(matches[0].brand) == "honda"
    assert matches[0].counters_checked and matches[0].counters_ok == matches[0].counters_checked
    assert "Honda" in verdict(matches)


def test_simulator_is_not_a_catalog_car():
    store = MessageStore()
    clock = SimulatorClock(VehicleSimulator(seed=1), 0.0)
    for t in range(1, 31):
        store.ingest(clock.advance(float(t)))
    matches = identify(observations_from_store(store))
    assert not is_match(matches)
    assert verdict(matches).startswith("Ningún DBC")
