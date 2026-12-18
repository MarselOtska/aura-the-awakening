"""Inference pipeline decoupled from any render loop.

capture thread -> DropOldestQueue(maxsize=2) -> inference worker thread -> publish callback

The queue never blocks the producer: when full, the oldest frame is discarded and
counted. Latency is measured per frame from the capture timestamp to the moment the
result is published.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

import numpy as np

T = TypeVar("T")


@dataclass(slots=True)
class Frame:
    seq: int
    t_capture: float  # time.perf_counter() seconds
    image: Any  # np.ndarray (RGB, already mirrored) or anything the infer fn accepts


class DropOldestQueue(Generic[T]):
    """Bounded, thread-safe, non-blocking producer. put() drops the oldest item when full."""

    def __init__(self, maxsize: int = 2) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self.maxsize = maxsize
        self._items: deque[T] = deque()
        self._cond = threading.Condition()
        self.dropped = 0
        self.put_count = 0
        self._closed = False

    def put(self, item: T) -> bool:
        """Enqueue; returns True if an older item was dropped to make room."""
        with self._cond:
            dropped = False
            if len(self._items) >= self.maxsize:
                self._items.popleft()
                self.dropped += 1
                dropped = True
            self._items.append(item)
            self.put_count += 1
            self._cond.notify()
            return dropped

    def get(self, timeout: float | None = None) -> T | None:
        """Pop the oldest item; None on timeout or after close()."""
        with self._cond:
            if not self._cond.wait_for(lambda: self._items or self._closed, timeout):
                return None
            if not self._items:
                return None
            return self._items.popleft()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def __len__(self) -> int:
        with self._cond:
            return len(self._items)


class LatencyStats:
    """Rolling window of samples (ms) with percentiles."""

    def __init__(self, window: int = 300) -> None:
        self._samples: deque[float] = deque(maxlen=window)
        self._lock = threading.Lock()
        self.count = 0

    def add(self, ms: float) -> None:
        with self._lock:
            self._samples.append(ms)
            self.count += 1

    def percentiles(self) -> dict[str, float]:
        with self._lock:
            if not self._samples:
                return {"p50": 0.0, "p95": 0.0}
            arr = np.fromiter(self._samples, dtype=np.float64)
        p50, p95 = np.percentile(arr, [50, 95])
        return {"p50": round(float(p50), 3), "p95": round(float(p95), 3)}


InferFn = Callable[[Frame], Any]
PublishFn = Callable[[Frame, Any, dict[str, float]], None]


class InferencePipeline:
    def __init__(self, infer: InferFn, publish: PublishFn, maxsize: int = 2) -> None:
        self.queue: DropOldestQueue[Frame] = DropOldestQueue(maxsize)
        self._infer = infer
        self._publish = publish
        self.infer_ms = LatencyStats()
        self.latency_ms = LatencyStats()  # capture -> result published
        self.processed = 0
        self.errors = 0
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._fps_window: deque[float] = deque(maxlen=60)

    def submit(self, image: Any, t_capture: float | None = None) -> Frame:
        """Called by the capture side. Never blocks."""
        self._seq += 1
        frame = Frame(self._seq, t_capture if t_capture is not None else time.perf_counter(), image)
        self.queue.put(frame)
        return frame

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="aura-inference", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self.queue.close()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def run_once(self, timeout: float | None = 0.0) -> bool:
        """Process at most one queued frame on the calling thread (tests, benchmarks)."""
        frame = self.queue.get(timeout)
        if frame is None:
            return False
        self._process(frame)
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            frame = self.queue.get(timeout=0.1)
            if frame is not None:
                self._process(frame)

    def _process(self, frame: Frame) -> None:
        t0 = time.perf_counter()
        try:
            result = self._infer(frame)
        except Exception:  # keep the worker alive; a bad frame must not kill tracking
            self.errors += 1
            return
        t1 = time.perf_counter()
        timing = {"inferMs": (t1 - t0) * 1000.0, "latencyMs": (t1 - frame.t_capture) * 1000.0}
        self.infer_ms.add(timing["inferMs"])
        self._publish(frame, result, timing)
        self.latency_ms.add((time.perf_counter() - frame.t_capture) * 1000.0)
        self.processed += 1
        self._fps_window.append(t1)

    def fps(self) -> float:
        w = self._fps_window
        if len(w) < 2 or w[-1] == w[0]:
            return 0.0
        return round((len(w) - 1) / (w[-1] - w[0]), 2)

    def stats(self) -> dict[str, Any]:
        """Protocol `stats` body: {fps, inferMs:{p50,p95}, dropped, queue} plus extras."""
        return {
            "fps": self.fps(),
            "inferMs": self.infer_ms.percentiles(),
            "latencyMs": self.latency_ms.percentiles(),
            "dropped": self.queue.dropped,
            "queue": len(self.queue),
            "processed": self.processed,
            "errors": self.errors,
        }


class CameraSource:
    """OpenCV capture thread feeding a pipeline with mirrored RGB frames."""

    def __init__(self, pipeline: InferencePipeline, index: int = 0, width: int = 640,
                 height: int = 480) -> None:
        self.pipeline, self.index, self.width, self.height = pipeline, index, width, height
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.opened = False
        self.frames = 0

    def start(self) -> bool:
        import cv2

        cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self.opened = True

        def loop() -> None:
            while not self._stop.is_set():
                ok, bgr = cap.read()
                if not ok:
                    time.sleep(0.01)
                    continue
                t = time.perf_counter()
                rgb = cv2.cvtColor(cv2.flip(bgr, 1), cv2.COLOR_BGR2RGB)
                self.frames += 1
                self.pipeline.submit(rgb, t)
            cap.release()

        self._thread = threading.Thread(target=loop, name="aura-capture", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2.0)
