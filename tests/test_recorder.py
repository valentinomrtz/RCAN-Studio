"""Tests del Recorder: formatos, sidecar JSON y condiciones de parada."""

from __future__ import annotations

import json
import re
from datetime import datetime

import can
import pytest

import reversecan
from reversecan.core.simulator import SimulatorClock, VehicleSimulator
from reversecan.core.sources import Recorder, SessionMetadata, default_recording_name


def sim_frames(seconds: float = 1.0):
    clock = SimulatorClock(VehicleSimulator(seed=1), 1000.0)
    return clock.advance(1000.0 + seconds)


def reread(path) -> int:
    with can.LogReader(str(path)) as r:
        return sum(1 for _ in r)


@pytest.mark.parametrize("ext", [".asc", ".csv"])
def test_record_and_reread(tmp_path, ext):
    frames = sim_frames()
    path = tmp_path / f"cap{ext}"
    rec = Recorder(str(path))
    rec.write(frames)
    rec.close()
    assert rec.count == len(frames) > 100
    assert reread(path) == len(frames)


def test_sidecar_fields(tmp_path):
    frames = sim_frames()
    path = tmp_path / "cap.asc"
    md = SessionMetadata(source="Simulador", interface="virtual", channel="c0", bitrate=500_000,
                         vehicle="Coche ñ", project="P", comment="línea 1 ✓")
    rec = Recorder(str(path), metadata=md)
    assert (tmp_path / "cap.asc.json").exists()  # sidecar inicial
    rec.write(frames)
    rec.note_errors(3)
    rec.note_errors(2)
    rec.close()
    raw = (tmp_path / "cap.asc.json").read_text(encoding="utf-8")
    assert "Coche ñ" in raw and "✓" in raw  # ensure_ascii=False
    data = json.loads(raw)
    assert data["frame_count"] == len(frames)
    assert data["error_frames"] == 5
    assert data["format"] == ".asc"
    assert data["app_version"] == reversecan.__version__
    assert data["stop_reason"] == "manual"
    assert data["bitrate"] == 500_000 and data["read_only"] is True
    assert data["duration_s"] == pytest.approx(frames[-1].timestamp - frames[0].timestamp, abs=1e-5)
    datetime.fromisoformat(data["started_at"])
    datetime.fromisoformat(data["ended_at"])
    assert "\n  " in raw  # indent 2


def test_stop_by_frames_exact_across_batches(tmp_path):
    frames = sim_frames()
    path = tmp_path / "cap.csv"
    rec = Recorder(str(path), stop_after_frames=50)
    rec.write(frames[:30])
    assert not rec.stopped
    rec.write(frames[30:200])
    assert rec.stopped and rec.stop_reason == "frames" and rec.count == 50
    rec.write(frames[200:])
    rec.close()
    assert rec.count == 50
    assert reread(path) == 50
    assert json.loads((tmp_path / "cap.csv.json").read_text(encoding="utf-8"))["stop_reason"] == "frames"


def test_stop_by_frames_exact_on_batch_boundary(tmp_path):
    frames = sim_frames()
    rec = Recorder(str(tmp_path / "c.asc"), stop_after_frames=20)
    rec.write(frames[:20])
    assert rec.stopped and rec.count == 20
    rec.close()


def test_stop_by_time(tmp_path):
    frames = sim_frames(2.0)
    path = tmp_path / "cap.asc"
    rec = Recorder(str(path), stop_after_s=0.5)
    rec.write(frames)
    rec.close()
    assert rec.stop_reason == "time"
    expected = [f for f in frames if f.timestamp - frames[0].timestamp <= 0.5]
    assert rec.count == len(expected) < len(frames)
    assert reread(path) == len(expected)


def test_close_idempotent_and_write_after_close(tmp_path):
    frames = sim_frames(0.2)
    rec = Recorder(str(tmp_path / "cap.asc"))
    rec.write(frames)
    rec.close()
    first = (tmp_path / "cap.asc.json").read_text(encoding="utf-8")
    rec.close()
    rec.write(frames)
    assert rec.count == len(frames)
    assert (tmp_path / "cap.asc.json").read_text(encoding="utf-8") == first
    assert rec.path.endswith("cap.asc")


def test_default_name_format(tmp_path):
    name = default_recording_name(tmp_path, ".csv", now=datetime(2026, 12, 17, 15, 42, 7))
    assert name.endswith("captura_2026-12-17_15-42-07.csv")
    assert default_recording_name(tmp_path, "asc", now=datetime(2026, 1, 2, 3, 4, 5)).endswith(
        "captura_2026-01-02_03-04-05.asc"
    )
    assert re.search(r"captura_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.asc$", default_recording_name(tmp_path))
