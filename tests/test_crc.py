"""CRC-8: identificación del polinomio sin conocer init, xorout ni bytes añadidos."""

from __future__ import annotations

import numpy as np
import pytest

from reversecan.core.crc import crc8, identify_crc

# Vectores de comprobación del catálogo reveng (cadena "123456789").
CHECK = b"123456789"


@pytest.mark.parametrize(("poly", "init", "xorout", "refl", "check"), [
    (0x07, 0x00, 0x00, False, 0xF4),  # CRC-8/SMBUS
    (0x1D, 0xFF, 0xFF, False, 0x4B),  # CRC-8/SAE-J1850
    (0x2F, 0xFF, 0xFF, False, 0xDF),  # CRC-8/AUTOSAR
    (0x31, 0x00, 0x00, True, 0xA1),  # CRC-8/MAXIM-DOW
])
def test_reference_crc_matches_reveng(poly, init, xorout, refl, check):
    assert crc8(CHECK, poly, init, xorout, refl) == check


def _frames(n=600, seed=0):
    rng = np.random.default_rng(seed)
    d = np.zeros((n, 8), dtype=np.uint8)
    d[:, 1] = np.arange(n) % 16  # contador en el nibble bajo
    d[:, 2:5] = rng.integers(0, 256, (n, 3))
    d[:, 5] = 0x40  # byte constante en medio
    d[:, 6] = (np.arange(n) // 7) % 256
    return d


def test_autosar_crc_in_byte_0_with_data_id():
    d = _frames()
    for row in d:  # CRC en el byte 0, sobre bytes 1-7 y un «data ID» constante añadido al final
        row[0] = crc8(bytes(row[1:]) + b"\x3A", 0x2F, 0xFF, 0xFF)
    m = identify_crc(d, 0)
    assert m is not None and m.poly == 0x2F and not m.reflected and not m.per_counter
    assert "AUTOSAR" in m.name


def test_j1850_crc_in_last_byte():
    d = _frames(seed=1)
    for row in d:
        row[7] = crc8(bytes(row[:7]), 0x1D, 0xFF, 0xFF)
    m = identify_crc(d, 7)
    assert m is not None and m.poly == 0x1D and "J1850" in m.name


def test_magic_byte_per_counter():
    """Estilo VW MQB / AUTOSAR E2E perfil 2: un byte mágico distinto por valor del contador."""
    d = _frames(n=1200, seed=2)
    magic = np.random.default_rng(9).integers(0, 256, 16)
    for row in d:
        row[0] = crc8(bytes(row[1:]) + bytes([int(magic[row[1] & 0x0F])]), 0x2F, 0xFF, 0xFF)
    assert identify_crc(d, 0) is None  # sin contador no cuadra
    m = identify_crc(d, 0, counter=d[:, 1] & 0x0F)
    assert m is not None and m.poly == 0x2F and m.per_counter


def test_random_byte_is_not_a_crc():
    d = _frames(seed=3)
    d[:, 7] = np.random.default_rng(4).integers(0, 256, d.shape[0])
    assert identify_crc(d, 7) is None
    assert identify_crc(d, 7, counter=d[:, 1] & 0x0F) is None


def test_proposal_and_inspector_label_crc():
    from reversecan.core.analysis import classify_bytes
    from reversecan.core.autodbc import BitStatistics, propose
    from reversecan.core.frame import CanFrame
    from reversecan.core.store import MessageStore

    d = _frames(n=800, seed=5)
    for row in d:
        row[7] = crc8(bytes(row[:7]), 0x1D, 0xFF, 0xFF)
    st = BitStatistics(64)
    st.update(d)
    crcs = [s for s in propose(st, d) if s.kind == "checksum"]
    assert len(crcs) == 1 and crcs[0].positions == tuple(range(56, 64)) and "J1850" in crcs[0].note
    store = MessageStore()
    store.ingest(CanFrame(i * 0.01, 0x321, bytes(row)) for i, row in enumerate(d))
    roles = classify_bytes(store.messages[(0x321, False)])
    assert roles[7].kind == "checksum" and "J1850" in roles[7].detail


def test_per_counter_mode_needs_varying_data():
    """Datos reales de VW: un mensaje de estado casi fijo «encajaba» con cualquier polinomio por contador."""
    rng = np.random.default_rng(5)
    n = 600
    d = np.zeros((n, 8), dtype=np.uint8)
    d[:, 1] = np.arange(n) % 16  # contador
    d[:, 2:] = 0x40  # el resto del mensaje no cambia nunca
    d[n // 2 :, 3] = 0x41  # salvo un único cambio de estado
    magic = rng.integers(0, 256, 16)
    for row in d:
        row[0] = crc8(bytes(row[1:]) + bytes([int(magic[row[1]])]), 0x2F, 0xFF, 0xFF)
    assert identify_crc(d, 0, counter=d[:, 1]) is None  # 32 combinaciones: no basta para afirmar un polinomio
