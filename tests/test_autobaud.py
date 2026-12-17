"""Tests de la detección automática de bitrate con buses falsos."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from reversecan.core.autobaud import (
    CANDIDATE_BITRATES,
    detect_bitrate,
    make_bus_opener,
    supports_autobaud,
)


def _msg(error: bool = False):
    return SimpleNamespace(is_error_frame=error, is_remote_frame=False)


class FakeBus:
    def __init__(self, kind: str, log: list):
        self.kind = kind  # "ok" | "error" | "silent" | "raise"
        self.closed = False
        self.log = log

    def recv(self, timeout=None):
        if self.kind == "raise":
            raise RuntimeError("fallo de hardware")
        if self.kind == "ok":
            return _msg()
        if self.kind == "error":
            return _msg(error=True)
        import time

        time.sleep(min(timeout or 0.01, 0.01))
        return None

    def shutdown(self):
        self.closed = True


def make_opener(kinds: dict[int, str]):
    buses: dict[int, FakeBus] = {}
    opened: list[int] = []

    def open_bus(rate: int):
        opened.append(rate)
        buses[rate] = FakeBus(kinds.get(rate, "silent"), opened)
        return buses[rate]

    return open_bus, buses, opened


def test_detects_250k_and_closes_all_buses():
    kinds = {500_000: "error", 250_000: "ok", 125_000: "error", 1_000_000: "error"}
    open_bus, buses, opened = make_opener(kinds)
    res = detect_bitrate(open_bus, window=0.05)
    assert res.bitrate == 250_000
    assert opened == [500_000, 250_000]  # parada temprana
    assert all(b.closed for b in buses.values())
    assert res.stats[0].error_frames > 0 and res.stats[0].valid_frames == 0
    assert "250 kbit/s" in res.summary


def test_no_traffic_returns_none():
    open_bus, buses, opened = make_opener({})
    res = detect_bitrate(open_bus, window=0.02)
    assert res.bitrate is None
    assert opened == list(CANDIDATE_BITRATES)
    assert all(b.closed for b in buses.values())
    assert "No se detectó" in res.summary


def test_cancel_before_start_and_during():
    ev = threading.Event()
    ev.set()
    open_bus, _, opened = make_opener({500_000: "ok"})
    res = detect_bitrate(open_bus, window=0.05, cancel=ev)
    assert res.bitrate is None and res.cancelled and opened == []
    assert "cancelada" in res.summary


def test_cancel_during_probe_closes_bus():
    ev = threading.Event()
    buses = []

    def open_bus(rate):
        b = FakeBus("silent", [])
        buses.append(b)
        ev.set()
        return b

    res = detect_bitrate(open_bus, window=1.0, cancel=ev)
    assert res.cancelled and len(buses) == 1 and buses[0].closed


def test_bus_closed_when_recv_raises():
    open_bus, buses, _ = make_opener({500_000: "raise"})
    with pytest.raises(RuntimeError):
        detect_bitrate(open_bus, window=0.05)
    assert buses[500_000].closed


def test_open_failure_is_recorded_and_continues():
    def open_bus(rate):
        if rate == 500_000:
            raise OSError("sin adaptador")
        return FakeBus("ok", [])

    res = detect_bitrate(open_bus, window=0.02)
    assert res.bitrate == 250_000
    assert res.stats[0].open_error == "sin adaptador"


def test_mixed_errors_above_threshold_rejected():
    class Mixed(FakeBus):
        n = 0

        def recv(self, timeout=None):
            Mixed.n += 1
            return _msg(error=Mixed.n % 2 == 0)

    res = detect_bitrate(lambda r: Mixed("ok", []), candidates=(500_000,), window=0.02)
    assert res.bitrate is None


def test_min_frames_respected():
    class Few(FakeBus):
        n = 0

        def recv(self, timeout=None):
            Few.n += 1
            return _msg() if Few.n <= 2 else None

    res = detect_bitrate(lambda r: Few("ok", []), candidates=(500_000,), window=0.05, min_frames=3)
    assert res.bitrate is None


def test_supports_autobaud():
    assert supports_autobaud("pcan") and supports_autobaud("slcan")
    assert not supports_autobaud("socketcan") and not supports_autobaud("virtual")


def test_make_bus_opener_uses_listen_only(monkeypatch):
    import can

    captured = {}
    monkeypatch.setattr(can, "Bus", lambda **kw: captured.update(kw) or "bus")
    assert make_bus_opener("vector", "0", {"app_name": "x"})(250_000) == "bus"
    assert captured == {
        "interface": "vector",
        "channel": "0",
        "bitrate": 250_000,
        "listen_only": True,
        "app_name": "x",
    }
    captured.clear()
    make_bus_opener("virtual", "c")(125_000)
    assert "listen_only" not in captured
