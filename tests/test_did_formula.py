"""Fase 5: fórmula de un DID a partir de valores anotados."""

from __future__ import annotations

import pytest

from reversecan.core.did_formula import fit_did


def _raw(*b):
    return bytes(b)


def test_u16_big_endian_with_scale_and_offset():
    # Temperatura del aceite = 0,1·(256·A + B) − 40, con la pantalla redondeando a 1 decimal.
    def encode(v):
        r = round((v + 40) / 0.1)
        return _raw(r >> 8, r & 0xFF)
    samples = [(encode(v), v) for v in (20.0, 55.3, 87.1, 103.9)]
    f = fit_did(samples)
    assert f.expression == "256·A + B" and f.scale == pytest.approx(0.1) and f.offset == pytest.approx(-40)
    assert not f.provisional
    assert f.text() == "valor = 0.1·(256·A + B) − 40"
    assert f.apply(encode(66.6)) == pytest.approx(66.6)


def test_single_byte_preferred_over_wider():
    samples = [(_raw(0, 80, 7), 40.0), (_raw(0, 120, 9), 80.0), (_raw(0, 200, 1), 160.0)]  # B − 40, el resto varía
    f = fit_did(samples)
    assert f.expression == "B" and f.scale == 1 and f.offset == -40


def test_two_points_are_provisional():
    f = fit_did([(_raw(10, 1), 5.0), (_raw(20, 3), 10.0)])
    assert f is not None and f.provisional


def test_signed_little_endian():
    def encode(v):
        return int(v / 0.5).to_bytes(2, "little", signed=True)
    samples = [(encode(v), v) for v in (-30.5, -2.0, 0.0, 12.5, 100.0)]
    f = fit_did(samples)
    assert f.expression == "s16(BA)" and f.scale == pytest.approx(0.5) and f.offset == 0


def test_linear_combination_fallback():
    # valor = 0,5·A + 2·B (no es ningún entero de 8/16 bits); A + B/256 no serviría: es (256·A + B)/256.
    samples = [(_raw(a, b), 0.5 * a + 2 * b) for a, b in ((1, 0), (2, 128), (3, 64), (5, 200), (7, 13))]
    f = fit_did(samples, resolution=1e-6)
    assert f.weights and f.apply(_raw(4, 32)) == pytest.approx(66)


def test_unrelated_values_give_no_formula():
    assert fit_did([(_raw(1), 3.0), (_raw(2), 50.0), (_raw(3), 4.0), (_raw(4), 90.0)]) is None


def test_notes_drive_physical_series_and_round_trip(tmp_path):
    from reversecan.core.diag import analyze
    from reversecan.core.did_formula import DidNotes
    from reversecan.core.frame import CanFrame
    from reversecan.core.project import Project

    def exchange(t, raw):  # 22 11 5C → 62 11 5C hi lo
        return [CanFrame(t, 0x7E0, bytes([3, 0x22, 0x11, 0x5C, 0, 0, 0, 0])),
                CanFrame(t + 0.01, 0x7E8, bytes([5, 0x62, 0x11, 0x5C, raw >> 8, raw & 0xFF, 0, 0]))]
    raws = [600, 750, 873, 1000, 1271]
    frames = [f for i, r in enumerate(raws) for f in exchange(i * 1.0, r)]
    report = analyze(frames)
    responses = [m for m in report.messages if m.did == 0x115C]
    assert len(responses) == 5 and responses[0].value == bytes([600 >> 8, 600 & 0xFF])

    notes = DidNotes()
    for m in responses[:3]:  # el usuario anota lo que mostraba la herramienta: 0,1·raw − 40
        f = notes.add(m.key, m.did, m.value, round(int.from_bytes(m.value, "big") * 0.1 - 40, 1),
                      name="Temperatura aceite", unit="°C")
    assert f.text() == "valor = 0.1·(256·A + B) − 40" and not f.provisional
    series = analyze(frames, notes).series["UDS · Temperatura aceite (°C)"]
    assert series[1] == pytest.approx([20.0, 35.0, 47.3, 60.0, 87.1])
    assert "valor = 0.1·(256·A + B) − 40" in notes.describe()[0]

    p = Project(did_values=notes.to_json())
    p.save(tmp_path / "p.rcproj")
    again = DidNotes.from_json(Project.load(tmp_path / "p.rcproj").did_values)
    assert again.formula((0x7E8, False), 0x115C).text() == f.text()
    assert again.label((0x7E8, False), 0x115C) == "UDS · Temperatura aceite (°C)"
