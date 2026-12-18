import threading
import time

import pytest

from aura_engine.pipeline import DropOldestQueue, InferencePipeline, LatencyStats


def test_queue_drop_oldest_counts():
    q: DropOldestQueue[int] = DropOldestQueue(2)
    assert q.put(1) is False
    assert q.put(2) is False
    assert q.put(3) is True
    assert q.put(4) is True
    assert q.dropped == 2 and q.put_count == 4 and len(q) == 2
    assert q.get(0) == 3 and q.get(0) == 4
    assert q.get(0.01) is None


def test_queue_close_unblocks_consumer():
    q: DropOldestQueue[int] = DropOldestQueue(2)
    got = []
    th = threading.Thread(target=lambda: got.append(q.get(5)))
    th.start()
    time.sleep(0.05)
    q.close()
    th.join(1)
    assert got == [None]


def test_queue_rejects_zero_size():
    with pytest.raises(ValueError):
        DropOldestQueue(0)


def test_latency_percentiles():
    s = LatencyStats()
    for v in range(1, 101):
        s.add(float(v))
    p = s.percentiles()
    assert p["p50"] == pytest.approx(50.5) and p["p95"] == pytest.approx(95.05)


def test_backpressure_slow_consumer_drops_but_stays_fresh():
    seen: list[int] = []
    pipe = InferencePipeline(lambda f: f.seq, lambda f, r, t: seen.append(r), maxsize=2)
    for i in range(10):
        pipe.submit(i)  # producer never blocks
    assert pipe.queue.dropped == 8
    while pipe.run_once():
        pass
    assert seen == [9, 10]  # only the freshest frames survive
    st = pipe.stats()
    assert st["dropped"] == 8 and st["queue"] == 0 and st["processed"] == 2


def test_threaded_pipeline_latency_and_drops():
    lat: list[float] = []

    def infer(frame):
        time.sleep(0.02)  # 50 fps worker
        return frame.seq

    pipe = InferencePipeline(infer, lambda f, r, t: lat.append(t["latencyMs"]), maxsize=2)
    pipe.start()
    t_end = time.perf_counter() + 0.6
    n = 0
    while time.perf_counter() < t_end:  # 200 fps producer
        pipe.submit(n)
        n += 1
        time.sleep(0.005)
    time.sleep(0.1)
    pipe.stop()
    st = pipe.stats()
    assert st["dropped"] > n * 0.5
    assert st["processed"] + st["dropped"] + st["queue"] == n
    # bounded queue keeps latency near 1-3 inference periods, never growing unbounded
    assert max(lat) < 150
    assert st["inferMs"]["p50"] >= 19


def test_worker_survives_infer_errors():
    out = []

    def infer(frame):
        if frame.seq == 1:
            raise RuntimeError("bad frame")
        return frame.seq

    pipe = InferencePipeline(infer, lambda f, r, t: out.append(r), maxsize=4)
    for i in range(3):
        pipe.submit(i)
    while pipe.run_once():
        pass
    assert out == [2, 3] and pipe.errors == 1
