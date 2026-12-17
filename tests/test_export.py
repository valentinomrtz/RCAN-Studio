from __future__ import annotations

import csv
from pathlib import Path

from reversecan.core.dbc import SignalDatabase
from reversecan.core.export import export_signals_csv
from reversecan.core.simulator import SimulatorClock, VehicleSimulator

DBC = Path(__file__).resolve().parents[1] / "examples" / "demo_vehicle.dbc"


def _frames(seconds: float = 2.0):
    return SimulatorClock(VehicleSimulator(seed=1), 0.0).advance(seconds)


def _read(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def test_long_format(tmp_path):
    db = SignalDatabase(str(DBC))
    out = tmp_path / "senales.csv"
    n = export_signals_csv(_frames(), db, out)
    rows = _read(out)
    assert rows[0] == ["tiempo_s", "id", "mensaje", "senal", "valor", "unidad", "texto"]
    assert len(rows) - 1 == n > 0
    names = {r[3] for r in rows[1:]}
    assert "EngineSpeed" in names or any("rpm" in r[5] for r in rows[1:])
    times = [float(r[0]) for r in rows[1:]]
    assert times == sorted(times) and times[0] >= 0


def test_wide_format_holds_last_values(tmp_path):
    db = SignalDatabase(str(DBC))
    out = tmp_path / "ancho.csv"
    n = export_signals_csv(_frames(), db, out, wide=True)
    rows = _read(out)
    header = rows[0]
    assert header[0] == "tiempo_s" and len(header) > 5
    assert len(rows) - 1 == n
    assert all(len(r) == len(header) for r in rows[1:])
    assert all(v != "" for v in rows[-1][1:])  # al final ya se conocen todas las señales


def test_frames_without_signals_are_skipped(tmp_path):
    db = SignalDatabase()
    assert export_signals_csv(_frames(0.5), db, tmp_path / "vacio.csv") == 0
