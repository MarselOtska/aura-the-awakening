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
from typing import Any, Generic, Protocol, TypeVar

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


class CameraUnavailable(Exception):
    def __init__(self, index: int) -> None:
        super().__init__(f"camera {index} unavailable")
        self.index = index


class Capture(Protocol):
    """Subset of cv2.VideoCapture used here (lets tests inject a fake)."""

    def isOpened(self) -> bool: ...  # noqa: N802

    def read(self) -> tuple[bool, Any]: ...

    def set(self, prop: int, value: float) -> bool: ...

    def release(self) -> None: ...


CaptureFactory = Callable[[int], Capture]
SubmitFn = Callable[[Any, float], Any]
StatusFn = Callable[[str], None]


def opencv_capture(index: int) -> Capture:
    import cv2

    return cv2.VideoCapture(index)  # type: ignore[return-value]


def _to_rgb_mirrored(bgr: Any) -> Any:
    import cv2

    return cv2.cvtColor(cv2.flip(bgr, 1), cv2.COLOR_BGR2RGB)


class CameraSource:
    """Capture thread feeding mirrored RGB frames to `submit(image, t_capture)`.

    open() succeeds only once a real frame arrives within `open_timeout_s`. While running,
    a stall longer than `stall_s` (camera unplugged, driver hiccup) reports status "lost",
    releases the device and retries with backoff; on success it reports "ok" again.
    """

    def __init__(self, submit: SubmitFn, index: int = 0, width: int = 640, height: int = 480, *,
                 factory: CaptureFactory = opencv_capture, convert: Callable[[Any], Any] = _to_rgb_mirrored,
                 open_timeout_s: float = 3.0, stall_s: float = 1.0,
                 backoff_s: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 5.0),
                 on_status: StatusFn | None = None) -> None:
        self.submit, self.index, self.width, self.height = submit, index, width, height
        self._factory, self._convert = factory, convert
        self.open_timeout_s, self.stall_s, self.backoff_s = open_timeout_s, stall_s, backoff_s
        self._on_status = on_status or (lambda _s: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cap: Capture | None = None
        self.status = "closed"
        self.frames = 0
        self.reconnects = 0

    def open(self) -> bool:
        try:
            cap = self._factory(self.index)
        except Exception:
            return False
        if not cap.isOpened():
            cap.release()
            return False
        cap.set(3, self.width)  # cv2.CAP_PROP_FRAME_WIDTH
        cap.set(4, self.height)  # cv2.CAP_PROP_FRAME_HEIGHT
        deadline = time.monotonic() + self.open_timeout_s
        while time.monotonic() < deadline and not self._stop.is_set():
            ok, frame = cap.read()
            if ok and frame is not None:
                self._cap = cap
                self._emit(frame)
                return True
            time.sleep(0.01)
        cap.release()
        return False

    def start(self) -> bool:
        if not self.open():
            return False
        self._set_status("ok")
        self._thread = threading.Thread(target=self._loop, name="aura-capture", daemon=True)
        self._thread.start()
        return True

    def _emit(self, frame: Any) -> None:
        t = time.perf_counter()
        self.frames += 1
        self.submit(self._convert(frame), t)

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._on_status(status)

    def _loop(self) -> None:
        last_ok = time.monotonic()
        while not self._stop.is_set():
            cap = self._cap
            ok, frame = cap.read() if cap is not None else (False, None)
            if ok and frame is not None:
                last_ok = time.monotonic()
                self._emit(frame)
                continue
            if time.monotonic() - last_ok < self.stall_s:
                time.sleep(0.01)
                continue
            self._set_status("lost")
            if cap is not None:
                cap.release()
            self._cap = None
            if self._reconnect():
                last_ok = time.monotonic()
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def _reconnect(self) -> bool:
        attempt = 0
        while not self._stop.is_set():
            delay = self.backoff_s[min(attempt, len(self.backoff_s) - 1)]
            if self._stop.wait(delay):
                return False
            if self.open():
                self.reconnects += 1
                self._set_status("ok")
                return True
            attempt += 1
        return False

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(self.open_timeout_s + 2.0)
            self._thread = None
        elif self._cap is not None:
            self._cap.release()
            self._cap = None


def probe_cameras(max_index: int = 4, factory: CaptureFactory = opencv_capture) -> list[int]:
    """Indices 0..max_index that open and deliver a frame."""
    found = []
    for i in range(max_index + 1):
        try:
            cap = factory(i)
        except Exception:
            continue
        try:
            if cap.isOpened() and cap.read()[0]:
                found.append(i)
        finally:
            cap.release()
    return found


def camera_help(index: int, available: list[int], platform: str | None = None) -> str:
    import sys

    platform = platform or sys.platform
    lines = [f"Camera {index} could not be opened or delivered no frame within 3 s."]
    if platform == "darwin":
        lines.append("macOS fix: System Settings > Privacy & Security > Camera, enable your "
                     "terminal app, then restart it.")
    lines.append(f"Available camera indices (probed 0..4): {available or 'none'}")
    if available and index not in available:
        lines.append(f"Try --index {available[0]}.")
    return "\n".join(lines)
