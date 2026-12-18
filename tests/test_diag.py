"""Diagnóstico pasivo: ISO-TP, UDS y OBD-II."""

from __future__ import annotations

from reversecan.core.diag import IsoTpAssembler, analyze, translate
from reversecan.core.frame import CanFrame

VIN = "JTMBFREV7HJ123456"  # WMI JTM = Toyota


def _f(t, arb, *data, ext=False):
    return CanFrame(t, arb, bytes(data) + b"\xaa" * (8 - len(data)), is_extended=ext)


def _vin_exchange(t0=0.0):
    """Petición 09 02 y respuesta multitrama (20 bytes: 49 02 01 + VIN)."""
    payload = bytes([0x49, 0x02, 0x01]) + VIN.encode()
    frames = [_f(t0, 0x7DF, 0x02, 0x09, 0x02),
              CanFrame(t0 + 0.01, 0x7E8, bytes([0x10, len(payload)]) + payload[:6]),
              _f(t0 + 0.012, 0x7E0, 0x30, 0x00, 0x00)]
    rest, seq, t = payload[6:], 1, t0 + 0.02
    while rest:
        frames.append(_f(t, 0x7E8, 0x20 | (seq & 0x0F), *rest[:7]))
        rest, seq, t = rest[7:], seq + 1, t + 0.001
    return frames


def test_isotp_multiframe_and_vin():
    report = analyze(_vin_exchange())
    assert report.vin == VIN and report.manufacturer == "Toyota"
    assert [m.response for m in report.messages] == [False, True]
    assert "VIN" in report.messages[1].detail


def test_isotp_drops_message_with_missing_frame():
    frames = _vin_exchange()
    del frames[4]  # se pierde la segunda consecutiva
    report = analyze(frames)
    assert report.vin == "" and len(report.messages) == 1


def test_obd_pids_become_series():
    frames = []
    for i in range(10):
        t = i * 0.5
        frames += [_f(t, 0x7DF, 0x02, 0x01, 0x0D), _f(t + 0.01, 0x7E8, 0x03, 0x41, 0x0D, 40 + i),
                   _f(t + 0.1, 0x7DF, 0x02, 0x01, 0x0C), _f(t + 0.11, 0x7E8, 0x04, 0x41, 0x0C, 0x1A, 0xF8)]
    report = analyze(frames)
    ts, ys = report.series["OBD-II · Velocidad (km/h)"]
    assert ys == [40.0 + i for i in range(10)] and ts[0] == 0.01
    assert report.series["OBD-II · RPM del motor (rpm)"][1][0] == 1726.0  # (0x1A·256 + 0xF8) / 4


def test_uds_services_and_negative_response():
    assert translate(bytes([0x10, 0x03])) == (False, "Control de sesión", "sesión extendida")
    assert translate(bytes([0x7F, 0x27, 0x35]))[2] == "Acceso de seguridad: clave no válida"
    resp, name, detail = translate(bytes([0x62, 0xF1, 0x89]) + b"SW 1.2.3")
    assert resp and name == "Leer dato (DID)" and "Versión de software" in detail and "SW 1.2.3" in detail
    assert translate(bytes([0x43, 0x02, 0x01, 0x33, 0xC1, 0x23]))[2] == "2 DTC: P0133, U0123"


def test_29_bit_diagnostic_ids_and_non_diag_traffic():
    frames = [_f(0.0, 0x18DB33F1, 0x02, 0x01, 0x05, ext=True), _f(0.01, 0x18DAF110, 0x03, 0x41, 0x05, 0x7B, ext=True),
              _f(0.02, 0x6A0, 0x05, 0x12, 0x34, 0x56, 0x78, 0x9A)]  # 0x6A0 periódico: primer byte no es servicio
    report = analyze(frames)
    assert len(report.messages) == 2
    assert report.series["OBD-II · Temperatura del refrigerante (°C)"][1] == [83.0]


def test_assembler_ignores_flow_control():
    asm = IsoTpAssembler()
    assert asm.feed(_f(0, 0x7E0, 0x30, 0x00, 0x00)) is None


def test_j1939_id_parsing():
    from reversecan.core.j1939 import name_for, parse

    ccvs = parse(0x18FEF100)  # prioridad 6, PGN 65265 (CCVS), SA 0x00
    assert (ccvs.priority, ccvs.pgn, ccvs.source, ccvs.destination) == (6, 65265, 0x00, None)
    assert name_for((0x18FEF100, True)) == "J1939 CCVS · PGN 65265 · SA 0x00"
    rqst = parse(0x18EA00F9)  # PDU1: PS = destino
    assert (rqst.pgn, rqst.destination, rqst.source) == (0xEA00, 0x00, 0xF9)
    assert name_for((0x18DAF110, True)) == ""  # diagnóstico ISO-TP, no un PGN J1939 conocido
    assert name_for((0x0C4, False)) == ""
