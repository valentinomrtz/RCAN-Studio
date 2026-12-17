"""Modo aprendizaje sobre el simulador: el reposo es crucero sin freno y la «acción» es frenar."""

from __future__ import annotations

import cantools
import pytest

from reversecan.core.dbc import SignalDatabase
from reversecan.core.learn import LearnConfig, LearnPhase, LearnSession, describe, signal_name, signal_spec
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore


def _drive(store: MessageStore, clock: SimulatorClock, session: LearnSession, until: float, step: float = 0.2):
    t = clock_time = None
    while True:
        clock_time = (store.latest_ts if store.t0 is not None else 0.0) + step
        if clock_time > until:
            break
        store.ingest(clock.advance(clock_time))
        t = store.latest_ts
        session.update(t)
        if session.phase is LearnPhase.DETECTED:
            break
    return t


def _session(cfg: LearnConfig | None = None):
    store = MessageStore()
    clock = SimulatorClock(VehicleSimulator(seed=4), 0.0)
    store.ingest(clock.advance(30.0))  # crucero estable (sin freno) hasta t=30 s
    session = LearnSession(store, "Freno", cfg or LearnConfig(baseline_s=2.0))
    session.start(store.latest_ts)
    return store, clock, session


def test_detects_brake_pedal_bit():
    store, clock, session = _session()
    _drive(store, clock, session, until=39.5)  # reposo + crucero: no debe detectar nada
    assert session.phase is LearnPhase.WAITING
    _drive(store, clock, session, until=45.0)  # a partir de 40 s el simulador frena
    assert session.phase is LearnPhase.PRESSED  # cambio visto: falta soltar para confirmar
    assert any(c.key == (0x2C1, False) for c in session.pressed)
    _drive(store, clock, session, until=62.0)  # a los 60 s suelta el freno
    assert session.phase is LearnPhase.DETECTED and session.confirmed
    c = session.candidate
    # Bit del pedal según el DBC de solución (BRAKE.BrakePedal): B1 bit 4, no la presión que oscila
    assert (c.key, c.kind, c.byte_index, c.bit) == ((0x2C1, False), "bit", 1, 4)
    assert "2C1h" in describe(c)


@pytest.mark.slow
def test_reject_keeps_listening_and_finds_another():
    store, clock, session = _session()
    _drive(store, clock, session, until=39.5)
    _drive(store, clock, session, until=62.0)
    first = session.candidate
    session.reject()
    assert session.phase is LearnPhase.WAITING and session.candidate is None
    _drive(store, clock, session, until=64.0)
    if session.phase is LearnPhase.DETECTED:
        assert session.candidate != first


def test_baseline_progress():
    store, _clock, session = _session(LearnConfig(baseline_s=4.0))
    now = store.latest_ts
    assert session.baseline_progress(now) == 0.0
    assert 0.4 < session.baseline_progress(now + 2.0) < 0.6


def test_signal_name_sanitizes():
    assert signal_name("Intermitente izq.") == "Intermitente_izq"
    assert signal_name("Marcha atrás") == "Marcha_atras"
    assert signal_name("3ª marcha") == "S_3a_marcha"
    assert signal_name("¿?") == "Senal"


def test_signal_spec_decodes_like_the_candidate():
    """La señal creada a partir de cada tipo de candidata lee exactamente ese campo."""
    from reversecan.core.finder import Candidate

    data = bytes([0x00, 0b0001_0000, 0x12, 0x34, 0, 0, 0, 0])
    key = (0x2C1, False)
    cases = [
        (Candidate(key, "bit", 1, 4, 0, 1, 1.0, ""), 1),
        (Candidate(key, "byte", 2, None, 0, 0, 1.0, ""), 0x12),
        (Candidate(key, "u16le", 2, None, 0, 0, 1.0, ""), 0x3412),
        (Candidate(key, "u16be", 2, None, 0, 0, 1.0, ""), 0x1234),
    ]
    for i, (cand, expected) in enumerate(cases):
        db = SignalDatabase()
        db.add_signal(key, 8, f"S{i}", **signal_spec(cand))
        assert db.decode_numeric(key, data)[f"S{i}"] == expected, cand.kind
    assert signal_spec(Candidate(key, "id", -1, None, 0, 0, 0.9, "")) is None
    assert cantools  # la dependencia está disponible
