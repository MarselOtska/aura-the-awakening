"""Glue: frames -> pipeline -> vision -> PROTOCOL messages (+ optional gesture actions).

Used by the local camera mode, the in-process `serve --camera` mode and the aiortc
receiver. The sink is called from the inference worker thread and must be thread-safe.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .gestures import GestureEngine
from .pipeline import CameraSource, Frame, InferencePipeline
from .vision import MODELS_DIR, VisionEngine

Message = dict[str, Any]
Sink = Callable[[Message], None]


def wall_ms_from_perf(t_perf: float) -> int:
    return int((time.time() - (time.perf_counter() - t_perf)) * 1000)


def landmarks_message(seq: int, t_ms: int, result: dict[str, Any]) -> Message:
    msg: Message = {"v": 1, "type": "landmarks", "seq": seq, "t": t_ms}
    if "face" in result:
        msg["face"] = result["face"]
    if "hands" in result:
        msg["hands"] = result["hands"]
    return msg


def stats_message(stats: dict[str, Any]) -> Message:
    return {"v": 1, "type": "stats", **stats}


class VisionRunner:
    def __init__(self, sink: Sink, *, emit_actions: bool = True, models_dir: Path = MODELS_DIR,
                 vision: VisionEngine | None = None) -> None:
        self._sink = sink
        self._vision = vision or VisionEngine(models_dir)
        self._gestures = GestureEngine() if emit_actions else None
        self.pipeline = InferencePipeline(self._infer, self._publish, maxsize=2)
        self._lock = threading.Lock()  # gestures are touched by the worker and capture threads
        self.camera = "n/a"

    def _infer(self, frame: Frame) -> dict[str, Any]:
        return self._vision.process(frame.image, int(frame.t_capture * 1000))

    def _publish(self, frame: Frame, result: dict[str, Any], timing: dict[str, float]) -> None:
        t_ms = wall_ms_from_perf(frame.t_capture)
        self._sink(landmarks_message(frame.seq, t_ms, result))
        if self._gestures is not None:
            with self._lock:
                actions = self._gestures.update(result, frame.t_capture * 1000.0)
            if actions:
                self._sink({"v": 1, "type": "actions", "t": t_ms, "actions": actions})

    def camera_status(self, status: str) -> None:
        """CameraSource callback. On loss, tracking goes to `lost` immediately."""
        self.camera = status
        if status == "lost" and self._gestures is not None:
            with self._lock:
                actions = self._gestures.force_lost(time.perf_counter() * 1000.0)
            if actions:
                self._sink({"v": 1, "type": "actions", "t": int(time.time() * 1000), "actions": actions})

    def submit(self, rgb: Any, t_capture: float | None = None) -> None:
        self.pipeline.submit(rgb, t_capture)

    def start(self) -> None:
        self.pipeline.start()

    def stop(self) -> None:
        self.pipeline.stop()
        self._vision.close()

    def stats_message(self) -> Message:
        return stats_message({**self.pipeline.stats(), "camera": self.camera})

    def open_camera(self, index: int = 0, width: int = 640, height: int = 480) -> CameraSource | None:
        source = CameraSource(self.submit, index, width, height, on_status=self.camera_status)
        return source if source.start() else None
