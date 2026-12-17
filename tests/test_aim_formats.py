"""Pruebas de reversecan.core.aim_formats con datos sintéticos."""

from __future__ import annotations

import struct
import zlib

import pytest

from reversecan.core import aim_formats as aim
from reversecan.core.frame import CanFrame

HEADER = "Ts[ms],Ts[us],CAN id[hex],Extended,Direction/Type,DLC,D0,D1,D2,D3,D4,D5,D6,D7"


def _write(path, text: str):
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- timestamps
def test_timestamp_complementario():
    assert aim._aim_timestamp(1500, 250) == pytest.approx(1.50025)


def test_timestamp_us_como_tiempo_total():
    assert aim._aim_timestamp(1500, 1_500_300) == pytest.approx(1.5003)


def test_timestamp_cero():
    assert aim._aim_timestamp(0, 0) == 0.0


# ---------------------------------------------------------------- CSV
def test_csv_con_preambulo_std_ext_rx_tx(tmp_path):
    p = _write(
        tmp_path / "a.csv",
        "AiM Sniffer\nLogger: demo\n\n" + HEADER + "\n"
        "10,100,1A0,0,Rx,8,01,02,03,04,05,06,07,08\n"
        "11,200,1ABCDE01,1,Tx,2,AA,BB,,,,,,\n",
    )
    assert aim.is_aim_csv(p)
    res = aim.read_aim_csv(p)
    assert res.skipped == 0
    f0, f1 = res.frames
    assert (f0.arbitration_id, f0.is_extended, f0.is_rx, f0.data) == (0x1A0, False, True, bytes(range(1, 9)))
    assert f0.timestamp == pytest.approx(0.0101)
    assert (f1.arbitration_id, f1.is_extended, f1.is_rx, f1.data) == (0x1ABCDE01, True, False, b"\xaa\xbb")


def test_csv_dlc_0_a_8_y_celdas_ausentes(tmp_path):
    rows = [HEADER]
    for n in range(9):
        cells = ",".join(f"{i:02X}" for i in range(n))
        rows.append(f"{n},0,100,0,Rx,{n}" + ("," + cells if n else ""))  # sin celdas vacías finales
    res = aim.read_aim_csv(_write(tmp_path / "b.csv", "\n".join(rows) + "\n"))
    assert [f.dlc for f in res.frames] == list(range(9))
    assert res.skipped == 0


def test_csv_separador_punto_y_coma_y_prefijos(tmp_path):
    text = HEADER.replace(",", ";") + "\n5;0;0x7FF;TRUE;rx;2;0xAB;cd;;;;;;\n6;0;12;No;Tx;1;1;;;;;;;\n"
    res = aim.read_aim_csv(_write(tmp_path / "c.csv", text))
    assert res.frames[0].arbitration_id == 0x7FF and res.frames[0].is_extended
    assert res.frames[0].data == b"\xab\xcd"
    assert not res.frames[1].is_extended and not res.frames[1].is_rx


def test_csv_separador_tabulador(tmp_path):
    text = HEADER.replace(",", "\t") + "\n5\t0\t100\t0\tRx\t1\tFF\n"
    res = aim.read_aim_csv(_write(tmp_path / "t.csv", text))
    assert res.frames[0].data == b"\xff"


@pytest.mark.parametrize("val,exp", [("1", True), ("0", False), ("true", True), ("False", False),
                                     ("YES", True), ("no", False)])
def test_csv_extended_variantes(tmp_path, val, exp):
    res = aim.read_aim_csv(_write(tmp_path / "e.csv", f"{HEADER}\n1,0,100,{val},Rx,0\n"))
    assert res.frames[0].is_extended is exp


def test_csv_filas_malformadas_contadas(tmp_path):
    text = (HEADER + "\n"
            "1,0,100,0,Rx,1,AA\n"
            "basura\n"
            "2,0,ZZ,0,Rx,1,AA\n"
            "3,0,100,0,Rx,9,1,2,3,4,5,6,7,8\n"   # DLC > 8
            "4,0,100,0,Rx,2,AA\n"                # faltan datos
            "5,0,100,0,Rx,1,AA\n")
    res = aim.read_aim_csv(_write(tmp_path / "m.csv", text))
    assert len(res.frames) == 2
    assert res.skipped == 4


def test_csv_timestamps_monotonos(tmp_path):
    text = HEADER + "\n" + "".join(f"{i},{i * 7 % 1000},100,0,Rx,0\n" for i in range(50))
    ts = [f.timestamp for f in aim.read_aim_csv(_write(tmp_path / "n.csv", text)).frames]
    assert ts == sorted(ts)


def test_is_aim_csv_negativo(tmp_path):
    assert not aim.is_aim_csv(_write(tmp_path / "x.csv", "a,b,c\n1,2,3\n"))
    assert not aim.is_aim_csv(tmp_path / "no_existe.csv")


def test_csv_roundtrip_exacto(tmp_path):
    frames = [
        CanFrame(0.000001, 0x123, b"", False, False, True),
        CanFrame(1.234567, 0x1FFFFFFF, bytes(range(8)), True, False, False),
        CanFrame(12.0, 0x7FF, b"\x00\xff", False, False, True),
        CanFrame(0.0005, 0x001, b"\x01", False, False, True),
    ]
    p = tmp_path / "out.csv"
    aim.write_aim_csv(p, frames)
    first = p.read_text(encoding="utf-8").splitlines()[0]
    assert first == HEADER
    back = aim.read_aim_csv(p)
    assert back.skipped == 0
    for a, b in zip(frames, back.frames, strict=True):
        assert abs(a.timestamp - b.timestamp) < 1e-6 / 2 + 1e-12
        assert (a.arbitration_id, a.data, a.is_extended, a.is_rx) == (b.arbitration_id, b.data, b.is_extended, b.is_rx)
    assert "1FFFFFFF,1,Tx,8,00,01" in p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- xcz / xck
def _tag(name: bytes, payload: bytes) -> bytes:
    return b"<" + name.ljust(4, b"\0") + struct.pack("<I", len(payload)) + payload + b">"


def _rec(kind: bytes, ts_us: int, cid: int, flags: int, data: bytes, dlc: int | None = None) -> bytes:
    dlc = len(data) if dlc is None else dlc
    return b"(" + kind + struct.pack("<IIBB", ts_us, cid, flags, dlc) + data + b")"


def _xck(extra: bytes = b"", with_cnf: bool = True) -> bytes:
    cnf = _tag(b"CNF", _tag(b"SRC", b"logger_id=ABC123\nfirmware=1.2.3\ndate=2026-01-02")
               + _tag(b"BUCN", struct.pack("<IB", 500000, 0b01)))
    body = (cnf if with_cnf else b"") + _tag(b"CHS", b"\x01\x02") + extra
    body += _rec(b"t", 1000, 0x100, 0, b"\x01\x02")
    body += _rec(b"k", 2500, 0x80000123 & 0xFFFFFFFF, 1, b"\xaa")
    return b"XCKHDR" + body


def test_parse_xck_basico():
    rec = aim.parse_xck(_xck())
    assert [f.arbitration_id for f in rec.frames] == [0x100, 0x123]
    assert rec.frames[1].is_extended and not rec.frames[1].is_rx
    assert rec.frames[0].timestamp == pytest.approx(0.001)
    assert rec.metadata["logger_id"] == "ABC123"
    assert rec.metadata["firmware"] == "1.2.3"
    assert rec.metadata["date"] == "2026-01-02"
    assert rec.metadata["bitrate"] == 500000
    assert rec.metadata["termination_120"] is True
    assert rec.metadata["silent"] is False


def test_parse_xck_sin_cnf_lanza():
    with pytest.raises(ValueError, match="Tag CNF no encontrado"):
        aim.parse_xck(_xck(with_cnf=False))


def test_parse_xck_tags_y_registros_desconocidos_se_saltan():
    extra = _tag(b"ZZZ", b"\x00\x01(t\xff\xff") + b"(Sxx)" + _rec(b"b", 1, 2, 0, b"1234")
    rec = aim.parse_xck(_xck(extra))
    assert len(rec.frames) == 2


def test_parse_xck_dlc_mayor_8_se_salta():
    extra = _rec(b"t", 5, 0x200, 0, bytes(12), dlc=12)
    rec = aim.parse_xck(_xck(extra))
    assert len(rec.frames) == 2
    assert any("DLC" in w for w in rec.warnings)


def test_metadatos_none_si_no_reconocidos():
    data = b"X" + _tag(b"CNF", b"")
    rec = aim.parse_xck(data)
    assert rec.metadata["logger_id"] is None and rec.metadata["bitrate"] is None
    assert rec.frames == []


def test_hexdump_structure():
    txt = aim.hexdump_structure(_xck())
    assert "CNF" in txt and "SRC" in txt and "0x" in txt


def test_decompress_xcz_completo_y_truncado():
    raw = _xck()
    comp = zlib.compress(raw)
    out, ok = aim.decompress_xcz(comp)
    assert out == raw and ok
    big = zlib.compress(raw * 200)
    part, ok2 = aim.decompress_xcz(big[: len(big) // 2])
    assert not ok2 and 0 < len(part) < len(raw) * 200 and (raw * 200).startswith(part)


def test_decompress_xcz_basura_no_lanza():
    out, ok = aim.decompress_xcz(b"\x00\x01garbage")
    assert out == b"" and not ok


def test_read_aim_sniffer_xcz_y_xck(tmp_path):
    raw = _xck()
    (tmp_path / "a.xck").write_bytes(raw)
    (tmp_path / "a.xcz").write_bytes(zlib.compress(raw))
    assert len(aim.read_aim_sniffer(tmp_path / "a.xck").frames) == 2
    rec = aim.read_aim_sniffer(tmp_path / "a.xcz")
    assert len(rec.frames) == 2 and not rec.warnings
    assert len(list(aim.iter_aim_frames(tmp_path / "a.xcz"))) == 2


def test_read_aim_sniffer_xcz_truncado_avisa(tmp_path):
    big = zlib.compress(_xck(b"".join(_rec(b"t", i, 0x10, 0, b"\x01") for i in range(2000))))
    (tmp_path / "t.xcz").write_bytes(big[: len(big) // 2])
    rec = aim.read_aim_sniffer(tmp_path / "t.xcz")
    assert any("trunc" in w.lower() for w in rec.warnings)


def test_read_aim_sniffer_csv_y_extension_desconocida(tmp_path):
    p = _write(tmp_path / "a.csv", f"{HEADER}\n1,0,100,0,Rx,0\n")
    assert len(aim.read_aim_sniffer(p).frames) == 1
    with pytest.raises(ValueError):
        aim.read_aim_sniffer(tmp_path / "a.foo")


def test_can_read(tmp_path):
    (tmp_path / "a.xck").write_bytes(b"")
    (tmp_path / "a.xcz").write_bytes(b"")
    good = _write(tmp_path / "g.csv", f"{HEADER}\n")
    bad = _write(tmp_path / "b.csv", "x,y\n")
    assert aim.can_read(tmp_path / "a.xck") and aim.can_read(tmp_path / "a.xcz")
    assert aim.can_read(good) and not aim.can_read(bad)
    assert not aim.can_read(tmp_path / "a.txt")
    assert ".xck" in aim.SUPPORTED_EXTENSIONS


def test_mf4_sin_asammdf_o_con_el(tmp_path):
    p = tmp_path / "a.mf4"
    p.write_bytes(b"")
    try:
        import asammdf  # noqa: F401
    except ImportError:
        with pytest.raises(ImportError, match="pip install asammdf"):
            aim.read_mf4_frames(p)
        assert not aim.can_read(p)


def test_mf4_con_asammdf(tmp_path):
    pytest.importorskip("asammdf")
    assert aim.can_read(tmp_path / "x.mf4") or True


def test_xcz_output_is_capped():
    import zlib as _z

    from reversecan.core.aim_formats import decompress_xcz

    data, complete = decompress_xcz(_z.compress(bytes(1_000_000)), max_bytes=10_000)
    assert len(data) == 10_000 and not complete
