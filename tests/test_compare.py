from __future__ import annotations

import can
import pytest

from reversecan.core.compare import compare_files, compare_recordings
from reversecan.core.frame import CanFrame


def _frames(arb_id: int, n: int, period: float, make, t0: float = 0.0) -> list[CanFrame]:
    return [CanFrame(t0 + i * period, arb_id, bytes(make(i))) for i in range(n)]


def _noise(i: int) -> list[int]:
    return [0x11, 0x22, 0, 0]


def _find(res, arb_id):
    return next(d for d in res.diffs if d.arbitration_id == arb_id)


def test_id_only_in_b():
    a = _frames(0x100, 30, 0.01, _noise)
    b = a + _frames(0x200, 30, 0.01, _noise)
    res = compare_recordings(a, b)
    d = _find(res, 0x200)
    assert d.status == "solo B"
    assert res.diffs[0] is d
    assert _find(res, 0x100).score == 0


def test_id_only_in_a():
    a = _frames(0x100, 30, 0.01, _noise) + _frames(0x300, 30, 0.01, _noise)
    b = _frames(0x100, 30, 0.01, _noise)
    assert _find(compare_recordings(a, b), 0x300).status == "solo A"


def test_bit_only_in_b_detected():
    a = _frames(0x100, 40, 0.01, lambda i: [0, 0x55, 0, 0])
    b = _frames(0x100, 40, 0.01, lambda i: [0, 0x55, (i // 5 % 2) << 3, 0])
    d = _find(compare_recordings(a, b), 0x100)
    assert d.bits_only_b == [(2, 3)]
    assert d.bits_only_a == []
    assert d.values_only_b == {2: [8]}
    assert d.score > 0
    assert "B2.3" in d.summary


def test_counter_byte_ignored():
    a = _frames(0x100, 60, 0.01, lambda i: [i % 16, 0, 0, 0])
    b = _frames(0x100, 60, 0.01, lambda i: [(i % 16) | (0x10 if i % 20 > 10 else 0), 0, 0, 0])
    # Byte 0 es un contador de 4 bits en A: con ignore_counters no cuenta como diferencia.
    ign = _find(compare_recordings(a, b, ignore_counters=True), 0x100)
    assert ign.bits_only_b == []
    raw = _find(compare_recordings(a, b, ignore_counters=False), 0x100)
    assert (0, 4) in raw.bits_only_b


def test_period_change_detected():
    a = _frames(0x100, 40, 0.010, _noise)
    b = _frames(0x100, 40, 0.020, _noise)
    d = _find(compare_recordings(a, b), 0x100)
    assert d.period_changed
    assert d.period_a == pytest.approx(10, rel=0.05)
    assert d.period_b == pytest.approx(20, rel=0.05)
    assert d.score > 0


def test_identical_captures_have_no_diffs():
    a = _frames(0x100, 40, 0.01, lambda i: [i % 3, 0, 1, 2]) + _frames(0x200, 40, 0.02, _noise)
    res = compare_recordings(a, list(a))
    assert all(d.score == 0 for d in res.diffs)
    assert res.relevant == []
    assert "Sin diferencias" in res.to_text()


def test_to_text_lists_ids():
    a = _frames(0x100, 30, 0.01, _noise)
    b = a + _frames(0x7FF, 30, 0.01, _noise)
    text = compare_recordings(a, b).to_text()
    assert "7FF" in text and "solo B" in text


def _write_asc(path, frames: list[CanFrame]) -> None:
    with can.Logger(str(path)) as log:
        for f in frames:
            log.on_message_received(can.Message(timestamp=f.timestamp, arbitration_id=f.arbitration_id, data=f.data,
                                                is_extended_id=f.is_extended))


@pytest.fixture
def two_files(tmp_path):
    a = _frames(0x100, 40, 0.01, lambda i: [0, 0, 0, 0], t0=1.0)
    b = _frames(0x100, 40, 0.01, lambda i: [0, 0, 0, (i // 4 % 2) << 1], t0=1.0) + _frames(0x321, 20, 0.01, _noise, 1.0)
    pa, pb = tmp_path / "a.asc", tmp_path / "b.asc"
    _write_asc(pa, a)
    _write_asc(pb, b)
    return pa, pb


def test_compare_files_roundtrip(two_files):
    res = compare_files(*two_files)
    assert _find(res, 0x321).status == "solo B"
    assert _find(res, 0x100).bits_only_b == [(3, 1)]


def test_compare_dialog_smoke(qtbot, two_files):
    from reversecan.ui.compare_dialog import CompareDialog

    pa, pb = two_files
    dlg = CompareDialog(None, str(pa), str(pb))
    qtbot.addWidget(dlg)
    dlg.compare()
    assert dlg.table.rowCount() > 0
    assert dlg.btn_copy.isEnabled()
    with qtbot.waitSignal(dlg.idActivated, timeout=1000) as sig:
        dlg.table.cellDoubleClicked.emit(0, 0)
    assert sig.args == [0x321, False]
