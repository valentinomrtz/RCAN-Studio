from pathlib import Path

import pytest

from reversecan.core.dbc import SignalDatabase
from reversecan.core.frame import CanFrame, format_id, parse_hex_bytes
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.sources import Recorder, SourceConfig, SourceKind, create_source
from reversecan.core.store import MessageStore

DBC = Path(__file__).resolve().parents[1] / "examples" / "demo_vehicle.dbc"


def test_parse_hex_bytes_variants():
    assert parse_hex_bytes("01 a2 FF") == b"\x01\xa2\xff"
    assert parse_hex_bytes("01A2FF") == b"\x01\xa2\xff"
    assert parse_hex_bytes("0x01,0x02") == b"\x01\x02"
    assert parse_hex_bytes("") == b""
    with pytest.raises(ValueError):
        parse_hex_bytes("123")
    with pytest.raises(ValueError):
        parse_hex_bytes("zz")


def test_format_id():
    assert format_id(0x25, False) == "025"
    assert format_id(0x18FEF100, True) == "18FEF100"


def test_store_tracks_changes_and_period():
    store = MessageStore()
    frames = [CanFrame(i * 0.01, 0x100, bytes([i & 0xFF, 0x55, 0])) for i in range(101)]
    new = store.ingest(frames)
    assert new == [(0x100, False)]
    stats = store.messages[(0x100, False)]
    assert stats.count == 101
    assert stats.period == pytest.approx(0.01, rel=1e-6)
    # byte 0 cambia siempre, byte 1 nunca
    assert stats.byte_change_count[0] == 100
    assert stats.byte_change_count[1] == 0
    # el bit 0 de un contador cambia en cada trama
    assert stats.bit_flip_ratio(0, 0) == pytest.approx(1.0)
    assert stats.bit_flip_ratio(1, 0) == 0.0
    assert len(stats.byte_values[0]) == 101
    assert store.relative(1.0) == pytest.approx(1.0)


def test_store_dlc_change_counts_as_change():
    store = MessageStore()
    store.ingest([CanFrame(0, 1, b"\x01"), CanFrame(1, 1, b"\x01\x02")])
    stats = store.messages[(1, False)]
    assert stats.byte_change_count[1] == 1
    assert stats.dlc == 2


def test_simulator_matches_demo_dbc():
    db = SignalDatabase(str(DBC))
    clock = SimulatorClock(VehicleSimulator(seed=1), 0.0)
    store = MessageStore()
    store.ingest(clock.advance(15.0))
    sim = clock.sim.s
    assert (0x18FEF100, True) in store.messages
    engine = db.decode_numeric((0x0C4, False), store.messages[(0x0C4, False)].data)
    assert engine["EngineRPM"] == pytest.approx(sim.rpm, abs=5)
    speed = db.decode_numeric((0x1A0, False), store.messages[(0x1A0, False)].data)
    assert speed["VehicleSpeed"] == pytest.approx(sim.speed_kmh, abs=2)
    steer = db.decode_numeric((0x025, False), store.messages[(0x025, False)].data)
    assert steer["SteeringAngle"] == pytest.approx(sim.steering_deg, abs=3)
    # checksums
    d = store.messages[(0x0C4, False)].data
    assert d[7] == sum(d[:7]) & 0xFF
    s = store.messages[(0x025, False)].data
    x = 0
    for b in s[:7]:
        x ^= b
    assert s[7] == x
    # periodos aproximados
    assert store.messages[(0x0C4, False)].period == pytest.approx(0.010, rel=0.1)
    assert store.messages[(0x500, False)].period == pytest.approx(1.0, rel=0.1)


def test_record_and_replay_roundtrip(tmp_path):
    frames = [CanFrame(1000 + i * 0.01, 0x123, bytes([i, 1, 2])) for i in range(50)]
    frames.append(CanFrame(1000.6, 0x18FEF100, b"\xff" * 8, is_extended=True))
    path = tmp_path / "cap.asc"
    rec = Recorder(str(path))
    rec.write(frames)
    rec.close()

    src = create_source(SourceConfig(kind=SourceKind.LOGFILE, log_path=str(path), replay_speed=0.0))
    src.start()
    kind, _ = src.events.get(timeout=10)
    src.stop()
    assert kind == "finished"
    got = []
    while not src.frames.empty():
        got.append(src.frames.get())
    assert len(got) == len(frames)
    assert got[0].arbitration_id == 0x123 and got[0].data == bytes([0, 1, 2])
    assert got[-1].is_extended


def test_simulator_source_runs():
    src = create_source(SourceConfig(kind=SourceKind.SIMULATOR))
    src.start()
    import time

    time.sleep(0.3)
    src.stop()
    assert not src.frames.empty()


def test_dbc_signal_creation_roundtrip(tmp_path):
    from reversecan.core.dbc import selection_to_signal, signal_bit_positions

    # Motorola 16 bits en bytes 0-1: arrastre desde B0 bit7 hasta B1 bit0 → start 7, longitud 16
    assert selection_to_signal((0, 7), (1, 0), "big_endian") == (7, 16)
    # Intel 16 bits en bytes 0-1: desde B0 bit0 hasta B1 bit7 → start 0, longitud 16
    assert selection_to_signal((0, 0), (1, 7), "little_endian") == (0, 16)
    assert signal_bit_positions(7, 16, "big_endian")[0] == (0, 7)
    assert signal_bit_positions(7, 16, "big_endian")[-1] == (1, 0)

    db = SignalDatabase()
    db.add_signal((0x0C4, False), 8, "Rpm", 7, 16, "big_endian", scale=0.25, unit="rpm")
    db.add_signal((0x1A0, False), 8, "Speed", 0, 16, "little_endian", scale=0.01)
    assert db.decode_numeric((0x0C4, False), bytes([0x0C, 0x80, 0, 0, 0, 0, 0, 0]))["Rpm"] == pytest.approx(0x0C80 * 0.25)
    assert db.decode_numeric((0x1A0, False), bytes([0x10, 0x27, 0, 0, 0, 0, 0, 0]))["Speed"] == pytest.approx(100.0)
    with pytest.raises(ValueError):
        db.add_signal((0x0C4, False), 8, "Rpm", 0, 8)
    path = tmp_path / "re.dbc"
    db.save(str(path))
    again = SignalDatabase(str(path))
    assert again.signal_names((0x0C4, False)) == ["Rpm"]
    assert again.decode_numeric((0x1A0, False), bytes([0x10, 0x27] + [0] * 6))["Speed"] == pytest.approx(100.0)


def test_add_signal_rejects_out_of_range_without_corrupting_db():
    db = SignalDatabase()
    with pytest.raises(ValueError):
        db.add_signal((0x100, False), 2, "Bad", 40, 8, "little_endian")  # bit 40 no cabe en 2 bytes
    assert len(db) == 0 and db.signal_names((0x100, False)) == []
    db.add_signal((0x100, False), 2, "Ok", 0, 8)
    with pytest.raises(ValueError):
        db.add_signal((0x100, False), 2, "Overlap", 4, 8)  # se solapa con Ok
    assert db.signal_names((0x100, False)) == ["Ok"]
    assert db.decode_numeric((0x100, False), b"\x2a\x00")["Ok"] == 42


def test_capture_gap_does_not_pollute_cycle_stats():
    from reversecan.core.frame import CanFrame
    from reversecan.core.store import MessageStore

    store = MessageStore()
    frames = [CanFrame(i * 0.01, 0x100, b"\x00") for i in range(20)]
    frames.append(CanFrame(60.0, 0x100, b"\x00"))  # hueco de un minuto (pausa)
    store.ingest(frames)
    st = store.messages[(0x100, False)]
    assert st.cycle_max < 0.02 and abs(st.period - 0.01) < 0.001


def test_trace_query_matching():
    from reversecan.core.frame import CanFrame, parse_trace_query

    f = CanFrame(0.0, 0xC4, bytes([0x12, 0x34, 0x1F]))
    assert parse_trace_query("c4").matches(f)
    assert parse_trace_query("C4 12 ?? 1F").matches(f)
    assert parse_trace_query("* 12 3?").matches(f)
    assert not parse_trace_query("c4 13").matches(f)
    assert not parse_trace_query("c4 12 34 1F 00").matches(f)  # patrón más largo que la trama
    assert not parse_trace_query("c4x").matches(f)  # pedido extendido
    assert parse_trace_query("18fef100x").matches(CanFrame(0.0, 0x18FEF100, b"", is_extended=True))
    with pytest.raises(ValueError):
        parse_trace_query("c4 123")
    with pytest.raises(ValueError):
        parse_trace_query("zz")
