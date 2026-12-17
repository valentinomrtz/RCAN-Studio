"""Banco de pruebas: la referencia, las métricas y los detectores base, sin conexión (simulador)."""

from __future__ import annotations

import numpy as np
import pytest

from bench.detectors import DETECTORS
from bench.metrics import score_message
from bench.run import evaluate
from bench.sources import simulator_trace
from bench.truth import bits_of, decode, layout_from_dbc, to_dbc, truth_from_dbc


@pytest.fixture(scope="module")
def sim():
    trace, db = simulator_trace(seconds=60)
    return trace, db, truth_from_dbc(db)


def test_layout_round_trip_matches_dbc(sim):
    _, db, _ = sim
    for msg in db.messages:
        for sig in msg.signals:
            le = sig.byte_order == "little_endian"
            assert to_dbc(layout_from_dbc(sig.name, sig.start, sig.length, le, sig.is_signed)) == (sig.start, sig.length, le)


def test_decode_matches_cantools(sim):
    trace, db, truth = sim
    for arb_id, mt in truth.items():
        msg = db.get_message_by_frame_id(arb_id)
        payload = trace.payloads(arb_id, mt.dlc, 200)
        bits = bits_of(payload)
        for lay in mt.signals:
            ref = [msg.decode(bytes(row), decode_choices=False, scaling=False)[lay.name] for row in payload]
            assert np.array_equal(decode(bits, lay), np.array(ref, dtype=np.int64)), lay.name


def test_perfect_detector_scores_one(sim):
    trace, _, truth = sim
    for arb_id, mt in truth.items():
        bits = bits_of(trace.payloads(arb_id, mt.dlc))
        s = score_message(bits, mt, mt.signals)
        assert s.f_plus.fp == s.f_plus.fn == 0
        assert s.signals_exact == s.signals_total
        assert max(s.errors, default=0.0) < 1e-9


def test_baselines_on_simulator(sim):
    trace, _, truth = sim
    res = evaluate(trace, truth, list(DETECTORS))
    assert res["constant"]["f1_minus"] == 0.0  # solo acierta cortes obvios, que f− no puntúa
    assert res["read"]["f1_plus"] > res["constant"]["f1_plus"]
    assert all(0.0 <= r["signal_error"] <= 1.0 for r in res.values())
