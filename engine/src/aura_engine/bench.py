"""Benchmarks: real MediaPipe inference latency, pipeline latency/backpressure and
gesture-engine throughput. Writes aura/docs/benchmarks/engine-<date>.json and .md."""

from __future__ import annotations

import datetime as dt
import json
import math
import platform
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from .gestures import GestureEngine
from .netutil import ENGINE_ROOT
from .pipeline import InferencePipeline
from .vision import MODELS_DIR, VisionEngine, models_available

DOCS_DIR = ENGINE_ROOT.parent / "docs" / "benchmarks"


def _pct(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {"n": 0}
    a = np.asarray(samples)
    p50, p95, p99 = np.percentile(a, [50, 95, 99])
    return {"n": len(samples), "mean": round(float(a.mean()), 4), "p50": round(float(p50), 4),
            "p95": round(float(p95), 4), "p99": round(float(p99), 4), "max": round(float(a.max()), 4)}


def _load_frame(name: str, size: tuple[int, int] = (640, 480)) -> np.ndarray | None:
    import cv2

    path = MODELS_DIR / f"sample_{name}.jpg"
    if not path.is_file():
        return None
    bgr = cv2.imread(str(path))
    h, w = bgr.shape[:2]
    tw, th = size
    scale = min(tw / w, th / h)
    resized = cv2.resize(bgr, (int(w * scale), int(h * scale)))
    canvas = np.full((th, tw, 3), 40, np.uint8)
    y0, x0 = (th - resized.shape[0]) // 2, (tw - resized.shape[1]) // 2
    canvas[y0:y0 + resized.shape[0], x0:x0 + resized.shape[1]] = resized
    return cv2.cvtColor(cv2.flip(canvas, 1), cv2.COLOR_BGR2RGB)


def bench_inference(frames: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    scenes: dict[str, np.ndarray | None] = {
        "portrait_face_and_hand": _load_frame("portrait"),
        "hand_thumb_up": _load_frame("thumb_up"),
        "hand_pointing": _load_frame("pointing_up"),
        "empty_noise": np.random.default_rng(0).integers(0, 255, (480, 640, 3), dtype=np.uint8),
    }
    for name, img in scenes.items():
        if img is None:
            out[name] = {"skipped": "sample image missing"}
            continue
        vision = VisionEngine()
        times: list[float] = []
        detected = 0
        rng = np.random.default_rng(1)
        for i in range(frames):
            shifted = np.roll(img, int(rng.integers(-3, 4)), axis=1)  # defeat trivial caching
            t0 = time.perf_counter()
            res = vision.process(shifted, i * 33)
            times.append((time.perf_counter() - t0) * 1000.0)
            detected += bool(res)
        vision.close()
        out[name] = {"inferMs": _pct(times[10:]), "detectionRate": round(detected / frames, 3),
                     "resolution": [img.shape[1], img.shape[0]]}
    return out


def bench_pipeline(frames: int, fps: float) -> dict[str, Any]:
    """Real inference behind the bounded queue; producer at `fps`."""
    img = _load_frame("portrait")
    if img is None:
        return {"skipped": "sample image missing"}
    vision = VisionEngine()
    latencies: list[float] = []
    lock = threading.Lock()

    def publish(frame: Any, result: Any, timing: dict[str, float]) -> None:
        with lock:
            latencies.append(timing["latencyMs"])

    pipe = InferencePipeline(lambda f: vision.process(f.image, int(f.t_capture * 1000)), publish, 2)
    pipe.start()
    period = 1.0 / fps
    t_next = time.perf_counter()
    for _ in range(frames):
        t_next += period
        pipe.submit(img)
        time.sleep(max(0.0, t_next - time.perf_counter()))
    time.sleep(0.3)
    stats = pipe.stats()
    pipe.stop()
    vision.close()
    return {"producerFps": fps, "submitted": frames, "processed": stats["processed"],
            "dropped": stats["dropped"], "dropRate": round(stats["dropped"] / frames, 3),
            "workerFps": stats["fps"], "captureToResultMs": _pct(latencies[10:]),
            "inferMs": stats["inferMs"]}


def _synthetic_samples(n: int) -> list[tuple[dict[str, Any], float]]:
    rng = np.random.default_rng(7)
    out = []
    for i in range(n):
        t = i * 33.3
        phase = (i // 45) % 4
        face = {"yaw": math.radians(15 * math.sin(i / 40)) + rng.normal(0, 0.004),
                "pitch": math.radians(8 * math.cos(i / 55)), "roll": 0.0, "nose": [0.5, 0.4],
                "conf": 0.95}
        pinch = 0.9 if phase == 1 else 0.2
        openness = 0.1 if phase == 2 else 0.9
        hand = {"side": "R", "pinch": pinch + rng.normal(0, 0.02), "openness": openness, "scale": 0.2,
                "tip": [0.5 + 0.2 * math.sin(i / 30), 0.5], "palm": [0.5, 0.6], "conf": 0.9}
        sample: dict[str, Any] = {"face": face, "hands": [hand]}
        if i % 300 > 280:
            sample = {}  # periodic tracking loss
        out.append((sample, t))
    return out


def bench_gestures(n: int = 50_000) -> dict[str, Any]:
    samples = _synthetic_samples(n)
    engine = GestureEngine()
    per_call: list[float] = []
    actions = 0
    t_start = time.perf_counter()
    for sample, t in samples:
        t0 = time.perf_counter_ns()
        actions += len(engine.update(sample, t))
        per_call.append((time.perf_counter_ns() - t0) / 1e6)
    total = time.perf_counter() - t_start
    return {"updates": n, "actions": actions, "updatesPerSec": round(n / total),
            "perUpdateMs": _pct(per_call)}


def check_camera(index: int, width: int, height: int) -> None:
    """Fail fast (before the long benchmarks) if the webcam cannot deliver a frame."""
    from .pipeline import CameraSource, CameraUnavailable

    probe = CameraSource(lambda *_: None, index, width, height)
    if not probe.open():
        raise CameraUnavailable(index)
    probe.stop()


def bench_webcam(seconds: float = 5.0, index: int = 0, width: int = 640, height: int = 480) -> dict[str, Any]:
    from .pipeline import CameraSource, CameraUnavailable

    vision = VisionEngine()
    lat: list[float] = []
    pipe = InferencePipeline(lambda f: vision.process(f.image, int(f.t_capture * 1000)),
                             lambda f, r, t: lat.append(t["latencyMs"]), 2)
    cam = CameraSource(pipe.submit, index, width, height)
    pipe.start()
    if not cam.start():
        pipe.stop()
        vision.close()
        raise CameraUnavailable(index)
    time.sleep(seconds)
    cam.stop()
    stats = pipe.stats()
    pipe.stop()
    vision.close()
    return {"seconds": seconds, "captured": cam.frames, **stats, "captureToResultMs": _pct(lat[5:])}


def _markdown(report: dict[str, Any]) -> str:
    lines = [f"# AURA engine benchmark {report['date']}", "",
             f"Machine: {report['machine']['platform']} / {report['machine']['processor']} / "
             f"Python {report['machine']['python']} / mediapipe {report['machine']['mediapipe']}", ""]
    inf = report.get("inference")
    if isinstance(inf, dict) and "skipped" not in inf:
        lines += ["## MediaPipe inference (face + hand landmarkers, CPU, 640x480, one frame)", "",
                  "| scene | p50 ms | p95 ms | p99 ms | detection rate |", "|---|---|---|---|---|"]
        for name, r in inf.items():
            if "inferMs" in r:
                m = r["inferMs"]
                lines.append(f"| {name} | {m['p50']} | {m['p95']} | {m['p99']} | {r['detectionRate']} |")
        lines.append("")
    else:
        lines += ["## MediaPipe inference", "", f"Skipped: {inf}", ""]
    for key, title in (("pipeline30", "Pipeline at 30 fps producer"), ("pipeline120", "Pipeline at 120 fps producer (backpressure)")):
        p = report.get(key)
        if isinstance(p, dict) and "captureToResultMs" in p:
            c = p["captureToResultMs"]
            lines += [f"## {title}", "",
                      f"- capture -> result: p50 {c['p50']} ms, p95 {c['p95']} ms",
                      f"- processed {p['processed']} / {p['submitted']}, dropped {p['dropped']} "
                      f"({p['dropRate'] * 100:.1f}%), worker {p['workerFps']} fps", ""]
    g = report["gestures"]
    m = g["perUpdateMs"]
    lines += ["## Gesture engine (pure Python, synthetic 30 Hz stream)", "",
              f"- {g['updates']} updates, {g['actions']} actions, {g['updatesPerSec']} updates/s",
              f"- per update: p50 {m['p50'] * 1000:.1f} us, p95 {m['p95'] * 1000:.1f} us, "
              f"max {m['max'] * 1000:.1f} us", ""]
    w = report.get("webcam")
    lines += ["## Webcam", "", f"{json.dumps(w) if w else 'not run (pass --webcam)'}", ""]
    return "\n".join(lines)


def run_bench(frames: int = 300, webcam: bool = False, out_dir: str | None = None,
              index: int = 0, width: int = 640, height: int = 480) -> dict[str, Any]:
    import mediapipe

    if webcam:
        check_camera(index, width, height)

    report: dict[str, Any] = {
        "date": dt.date.today().isoformat(),
        "machine": {"platform": platform.platform(), "processor": platform.processor() or platform.machine(),
                    "python": platform.python_version(), "mediapipe": mediapipe.__version__},
    }
    if models_available():
        report["inference"] = bench_inference(frames)
        report["pipeline30"] = bench_pipeline(frames, 30.0)
        report["pipeline120"] = bench_pipeline(frames, 120.0)
    else:
        report["inference"] = {"skipped": "models missing; run `aura-engine fetch-models`"}
    report["gestures"] = bench_gestures()
    if webcam and models_available():
        report["webcam"] = bench_webcam(index=index, width=width, height=height)
    dest = Path(out_dir) if out_dir else DOCS_DIR
    dest.mkdir(parents=True, exist_ok=True)
    stem = dest / f"engine-{report['date']}"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n")
    stem.with_suffix(".md").write_text(_markdown(report))
    print(_markdown(report))
    print(f"wrote {stem}.json and {stem}.md")
    return report
