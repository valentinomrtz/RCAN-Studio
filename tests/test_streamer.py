from __future__ import annotations

import time

import can
import pytest

from reversecan.core.frame import CanFrame
from reversecan.core.sources import SimulatorSource, SourceConfig, SourceKind
from reversecan.core.streamer import CanStreamer, StreamerConfig, bus_sender

TOL = 0.008


def make_frames(n=5, step=0.02, base=1000.0, **kw):
    return [CanFrame(base + i * step, 0x100 + i, bytes([i]), **kw) for i in range(n)]


class Recorder:
    def __init__(self):
        self.sent: list[tuple[float, CanFrame]] = []

    def __call__(self, frame):
        self.sent.append((time.perf_counter(), frame))


def run(frames, rec=None, wait=5.0, **cfg):
    rec = rec or Recorder()
    st = CanStreamer(frames, rec, StreamerConfig(**cfg))
    st.start()
    deadline = time.perf_counter() + wait
    while st.running and time.perf_counter() < deadline:
        time.sleep(0.002)
    st.stop()
    return st, rec


def wait_for(cond, timeout=2.0):
    end = time.perf_counter() + timeout
    while not cond() and time.perf_counter() < end:
        time.sleep(0.002)
    return cond()


def test_order_and_deltas_speed1():
    st, rec = run(make_frames())
    assert [f.arbitration_id for _, f in rec.sent] == [0x100 + i for i in range(5)]
    t0 = rec.sent[0][0]
    for i, (t, _) in enumerate(rec.sent):
        assert abs((t - t0) - i * 0.02) < TOL
    assert st.events.get_nowait()[0] == "finished"
    rep = st.timing_report()
    assert rep["samples"] == 5 and rep["max_ms"] < TOL * 1000
    print(f"lateness max={rep['max_ms']:.2f} ms mean={rep['mean_ms']:.2f} ms")


def test_speed_10_compresses():
    _, rec = run(make_frames(5, 0.1), speed=10.0)
    assert rec.sent[-1][0] - rec.sent[0][0] < 0.4 / 10 + TOL


def test_speed_zero_is_fast():
    _, rec = run(make_frames(5, 1.0), speed=0)
    assert len(rec.sent) == 5
    assert rec.sent[-1][0] - rec.sent[0][0] < 0.1


def test_repetitions():
    st, rec = run(make_frames(3, 0.002), repetitions=3)
    assert len(rec.sent) == 9
    assert st.progress[2] == 2


def test_loop_until_stop():
    rec = Recorder()
    st = CanStreamer(make_frames(2, 0.002), rec, StreamerConfig(loop=True))
    st.start()
    assert wait_for(lambda: len(rec.sent) > 6)
    assert st.running
    st.stop()
    assert not st.running
    assert st.progress[2] >= 2


def test_start_delay():
    t_start = time.perf_counter()
    _, rec = run(make_frames(2, 0.001), start_delay=0.1)
    assert rec.sent[0][0] - t_start >= 0.1 - 0.002


def test_pause_resume_shifts_timing():
    rec = Recorder()
    st = CanStreamer(make_frames(4, 0.05), rec)
    st.start()
    assert wait_for(lambda: len(rec.sent) >= 1)
    st.pause()
    assert st.paused
    time.sleep(0.01)
    n = len(rec.sent)
    time.sleep(0.25)
    assert len(rec.sent) <= n + 1  # como mucho una trama ya en vuelo
    n = len(rec.sent)
    assert n < 4
    t_resume = time.perf_counter()
    st.resume()
    assert not st.paused
    assert wait_for(lambda: not st.running)
    st.stop()
    assert len(rec.sent) == 4
    # La trama siguiente no se "pone al día" de golpe: respeta el hueco restante del original.
    assert rec.sent[-1][0] - t_resume > 0.05
    assert st.progress[3] < 0.2 + 0.25  # el tiempo en pausa no cuenta en elapsed


def test_only_tx_and_id_filter():
    frames = [
        CanFrame(1.0, 0x1, b"\x01", is_rx=True),
        CanFrame(1.001, 0x2, b"\x02", is_rx=False),
        CanFrame(1.002, 0x3, b"\x03", is_rx=False),
    ]
    _, rec = run(frames, only_tx=True)
    assert [f.arbitration_id for _, f in rec.sent] == [2, 3]
    _, rec = run(frames, id_filter={(0x1, False), (0x3, False)})
    assert [f.arbitration_id for _, f in rec.sent] == [1, 3]
    _, rec = run(frames, id_filter={(0x1, True)})  # extendido distinto: nada
    assert rec.sent == []


def test_empty_recording_finishes():
    st, rec = run([])
    assert rec.sent == []
    assert st.events.get_nowait()[0] == "finished"


def test_stop_clean_while_waiting():
    st = CanStreamer(make_frames(2, 30.0), Recorder())
    st.start()
    time.sleep(0.05)
    t = time.perf_counter()
    st.stop()
    assert time.perf_counter() - t < 0.5
    assert not st.running


def test_stop_while_paused():
    st = CanStreamer(make_frames(3, 0.05), Recorder())
    st.start()
    st.pause()
    time.sleep(0.02)
    st.stop()
    assert not st.running


def test_stop_timeout_raises():
    import threading

    gate = threading.Event()
    st = CanStreamer(make_frames(1), lambda f: gate.wait(2))
    st.start()
    time.sleep(0.05)
    with pytest.raises(TimeoutError):
        st.stop(timeout=0.05)
    gate.set()
    st.stop()


def test_send_error_posts_event_and_stops():
    calls = []

    def bad(frame):
        calls.append(frame)
        if len(calls) == 2:
            raise OSError("bus off")

    st, _ = run(make_frames(5, 0.001), rec=bad)
    assert len(calls) == 2
    kind, msg = st.events.get_nowait()
    assert kind == "error" and "bus off" in msg
    assert st.events.empty()


def test_on_sent_echo_is_tx():
    echoed = []
    st = CanStreamer(make_frames(2, 0.001), Recorder(), on_sent=echoed.append)
    st.start()
    assert wait_for(lambda: not st.running)
    st.stop()
    assert len(echoed) == 2
    assert all(not f.is_rx for f in echoed)
    assert abs(echoed[0].timestamp - time.time()) < 5


def test_for_source_read_only_refused():
    class RO:
        can_transmit = False

        def send(self, frame):  # pragma: no cover
            raise AssertionError

    with pytest.raises(PermissionError, match="solo lectura"):
        CanStreamer.for_source(RO(), make_frames())  # type: ignore[arg-type]


def test_for_source_simulator_sends():
    src = SimulatorSource(SourceConfig(kind=SourceKind.SIMULATOR))
    st = CanStreamer.for_source(src, make_frames(3, 0.001))
    st.start()
    assert wait_for(lambda: not st.running)
    st.stop()
    assert src.frames.qsize() == 3


def test_virtual_bus_integration():
    tx = can.Bus(interface="virtual", channel="t_streamer")
    rx = can.Bus(interface="virtual", channel="t_streamer")
    try:
        frames = [CanFrame(0.0, 0x123, b"\x01\x02"), CanFrame(0.01, 0x1ABCDE, b"\xff", is_extended=True)]
        st = CanStreamer(frames, bus_sender(tx))
        st.start()
        assert wait_for(lambda: not st.running)
        st.stop()
        got = [rx.recv(timeout=1.0) for _ in range(2)]
        assert [m.arbitration_id for m in got] == [0x123, 0x1ABCDE]
        assert got[0].data == b"\x01\x02" and got[1].is_extended_id
    finally:
        tx.shutdown()
        rx.shutdown()


def test_sent_frames_are_tx_with_current_time():
    import time as _t

    sent: list = []
    rec = [CanFrame(0.0, 0x10, b"\x01", is_rx=True), CanFrame(0.001, 0x11, b"\x02", is_rx=True)]
    s = CanStreamer(rec, sent.append, StreamerConfig(speed=0))
    before = _t.time()
    s.start()
    deadline = _t.perf_counter() + 2
    while s.running and _t.perf_counter() < deadline:
        _t.sleep(0.01)
    assert len(sent) == 2
    assert all(not f.is_rx and f.timestamp >= before for f in sent)


def test_pause_is_honored_at_max_speed():
    sent: list = []
    rec = [CanFrame(i * 0.001, 0x10, b"\x01") for i in range(2000)]
    holder: dict = {}

    def send(frame):
        sent.append(frame)
        if len(sent) == 10:
            holder["s"].pause()  # pausa desde dentro, a máxima velocidad

    s = CanStreamer(rec, send, StreamerConfig(speed=0))
    holder["s"] = s
    s.start()
    time.sleep(0.15)
    assert len(sent) == 10 and s.paused
    s.resume()
    time.sleep(0.3)
    assert len(sent) == 2000
    s.stop()


def test_oversized_frame_rejected_before_sending():
    with pytest.raises(ValueError):
        CanStreamer([CanFrame(0.0, 0x10, bytes(65))], lambda f: None)
