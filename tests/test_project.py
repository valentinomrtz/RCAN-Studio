from __future__ import annotations

from reversecan.core.project import (
    PlottedSeries,
    Project,
    key_from_text,
    key_to_text,
    notes_from_json,
    notes_to_json,
)


def test_key_text_roundtrip():
    for key in [(0x25, False), (0x18FEF100, True), (0x7FF, False)]:
        assert key_from_text(key_to_text(key)) == key
    assert key_to_text((0x18FEF100, True)) == "18FEF100x"


def test_notes_json_roundtrip_skips_bad_keys():
    notes = {(0xC4, False): "¿rpm?", (0x18FEF100, True): "velocidad J1939"}
    assert notes_from_json(notes_to_json(notes)) == notes
    assert notes_from_json({"zz": "x", "1A0": "ok"}) == {(0x1A0, False): "ok"}


def test_project_save_load_relative_paths(tmp_path):
    dbc = tmp_path / "coche.dbc"
    dbc.write_text("VERSION \"\"\n", encoding="utf-8")
    rec = tmp_path / "capturas" / "reposo.asc"
    rec.parent.mkdir()
    rec.write_text("", encoding="utf-8")
    p = Project(
        dbc_path=str(dbc),
        notes={"C4": "¿rpm?"},
        filter_text="c4, -25",
        plotted=[PlottedSeries("byte", "C4", "2"), PlottedSeries("sig", "25", "Angle")],
        recordings=[str(rec)],
    )
    path = tmp_path / "proyecto.rcproj"
    p.save(path)
    raw = path.read_text(encoding="utf-8")
    assert '"coche.dbc"' in raw and "capturas/reposo.asc" in raw  # rutas relativas
    loaded = Project.load(path)
    assert loaded.dbc_path == str(dbc.resolve())
    assert loaded.recordings == [str(rec.resolve())]
    assert loaded.notes == {"C4": "¿rpm?"}
    assert [s.as_tuple() for s in loaded.plotted] == [("byte", (0xC4, False), 2), ("sig", (0x25, False), "Angle")]


def test_project_rejects_newer_version(tmp_path):
    import json

    import pytest

    path = tmp_path / "p.rcproj"
    path.write_text(json.dumps({"version": 99}), encoding="utf-8")
    with pytest.raises(ValueError):
        Project.load(path)
