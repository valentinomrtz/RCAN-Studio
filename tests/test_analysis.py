import pytest

from reversecan.core.analysis import classify_bytes, detect_checksum, detect_counter, inspect_value
from reversecan.core.frame import CanFrame
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.store import MessageStore


@pytest.fixture(scope="module")
def sim_store():
    store = MessageStore()
    store.ingest(SimulatorClock(VehicleSimulator(seed=3), 0.0).advance(12.0))
    return store


def test_detects_counters_and_checksums_in_simulator(sim_store):
    engine = classify_bytes(sim_store.messages[(0x0C4, False)])
    assert engine[6].kind == "counter" and "nibble bajo" in engine[6].detail
    assert engine[7].kind == "checksum" and engine[7].detail == "SUM8"
    assert engine[5].kind == "const"
    steering = classify_bytes(sim_store.messages[(0x025, False)])
    assert steering[6].kind == "counter"
    assert steering[7].kind == "checksum" and steering[7].detail == "XOR8"
    speed = classify_bytes(sim_store.messages[(0x1A0, False)])
    assert speed[7].kind == "counter" and "byte" in speed[7].detail
    assert speed[0].kind == "signal"


def test_counter_rejects_random_data():
    import random

    rng = random.Random(0)
    frames = [bytes([rng.randrange(256)]) for _ in range(200)]
    assert detect_counter(frames, 0) == ""
    assert detect_checksum([bytes([rng.randrange(256), rng.randrange(256)]) for _ in range(200)], 1, 0x10) == ""


def test_reference_notch_highlights_only_new_bits():
    store = MessageStore()
    # Fase de referencia: el bit 0 del byte 0 parpadea (ruido)
    store.ingest(CanFrame(i * 0.01, 0x200, bytes([i & 1, 0])) for i in range(50))
    store.set_reference()
    stats = store.messages[(0x200, False)]
    assert not stats.changed_since_ref(0, 0)
    # Acción: el byte 1 cambia por primera vez
    store.ingest([CanFrame(1.0, 0x200, bytes([0, 0x10])), CanFrame(1.01, 0x300, b"\x01")])
    assert stats.changed_since_ref(1, 4)
    assert not stats.changed_since_ref(0, 0)  # el ruido sigue ignorado
    assert stats.bytes_changed_since_ref() == [1]
    assert store.messages[(0x300, False)].new_since_ref
    store.clear_reference()
    assert not stats.changed_since_ref(1, 4)


def test_inspect_value_types():
    data = bytes([0x01, 0x02, 0xFF, 0xFF])
    values = dict(inspect_value(data, 0))
    assert values["uint8"] == "1"
    assert values["uint16 LE"] == "513"
    assert values["uint16 BE"] == "258"
    assert values["int16 BE"] == "258"
    assert dict(inspect_value(data, 2))["int16 LE"] == "-1"
    assert dict(inspect_value(data, 3))["uint16 LE"] == "—"


def test_xor_checksum_assigned_to_single_byte(sim_store):
    roles = classify_bytes(sim_store.messages[(0x025, False)])
    assert [r.kind for r in roles].count("checksum") == 1


def test_slow_ramp_is_not_a_counter():
    # Señal que sube de 1 en 1 pero solo cada 10 tramas: no es un contador.
    frames = [bytes([i // 10 & 0xFF]) for i in range(400)]
    assert detect_counter(frames, 0) == ""
