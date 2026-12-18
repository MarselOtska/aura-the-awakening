"""Download MediaPipe Tasks models (and benchmark sample images) into engine/models/."""

from __future__ import annotations

import urllib.request
from pathlib import Path

from .vision import MODELS_DIR

MODEL_BASE = "https://storage.googleapis.com/mediapipe-models"
ASSET_BASE = "https://storage.googleapis.com/mediapipe-assets"
FILES: dict[str, str] = {
    "face_landmarker.task": f"{MODEL_BASE}/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
    "hand_landmarker.task": f"{MODEL_BASE}/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
    "sample_portrait.jpg": f"{ASSET_BASE}/portrait.jpg",
    "sample_thumb_up.jpg": f"{ASSET_BASE}/thumb_up.jpg",
    "sample_pointing_up.jpg": f"{ASSET_BASE}/pointing_up.jpg",
}


def fetch_models(dest: Path = MODELS_DIR, force: bool = False) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, url in FILES.items():
        path = dest / name
        if path.is_file() and path.stat().st_size > 0 and not force:
            continue
        tmp = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as fh:  # noqa: S310 (fixed https URLs)
            while chunk := resp.read(1 << 16):
                fh.write(chunk)
        tmp.replace(path)
        written.append(path)
    return written
