"""MediaPipe Tasks wrapper producing the PROTOCOL landmark shape.

Input frames must already be mirrored (selfie view) RGB uint8. MediaPipe's handedness
assumes mirrored input, so side labels are correct for the user.

Privacy: no identity features, no blendshapes. Only head pose, nose point and coarse
hand features leave this module.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .netutil import ENGINE_ROOT

MODELS_DIR = ENGINE_ROOT / "models"
FACE_MODEL = "face_landmarker.task"
HAND_MODEL = "hand_landmarker.task"

# hand landmark indices
WRIST, THUMB_TIP, INDEX_MCP, INDEX_TIP, MIDDLE_MCP = 0, 4, 5, 8, 9
FINGER_TIPS = (8, 12, 16, 20)
PALM_POINTS = (0, 5, 9, 13, 17)
NOSE_TIP = 1

# pinch: thumb-index distance / palm size. <= CLOSE -> 1.0, >= FAR -> 0.0
PINCH_CLOSE, PINCH_FAR = 0.25, 0.9
# openness: mean fingertip-wrist distance / palm size. Fist ~1.0, open hand ~1.9+
OPEN_MIN, OPEN_MAX = 1.05, 1.9


def models_available(models_dir: Path = MODELS_DIR) -> bool:
    return (models_dir / FACE_MODEL).is_file() and (models_dir / HAND_MODEL).is_file()


def euler_from_matrix(m: np.ndarray) -> tuple[float, float, float]:
    """(yaw, pitch, roll) radians from a 4x4 or 3x3 face transformation matrix.

    MediaPipe camera space is right-handed, x right, y up, z towards the viewer.
    yaw > 0: face turns towards screen right (of the mirrored frame).
    pitch > 0: face looks up. roll > 0: head tilts counter-clockwise on screen.
    """
    r = np.asarray(m, dtype=np.float64)[:3, :3]
    fx, fy, fz = r[0, 2], r[1, 2], r[2, 2]  # face forward axis in camera space
    yaw = math.atan2(fx, fz)
    pitch = math.atan2(fy, math.hypot(fx, fz))
    roll = math.atan2(r[1, 0], r[0, 0])
    return yaw, pitch, roll


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def hand_features(points: np.ndarray, aspect: float) -> dict[str, Any]:
    """points: (21, 2) normalized image coords. aspect = width / height."""
    p = points.astype(np.float64).copy()
    scaled = p * np.array([aspect, 1.0])  # isotropic space for distances
    palm_size = float(np.linalg.norm(scaled[MIDDLE_MCP] - scaled[WRIST])) or 1e-6
    pinch_d = float(np.linalg.norm(scaled[THUMB_TIP] - scaled[INDEX_TIP])) / palm_size
    pinch = _clamp01((PINCH_FAR - pinch_d) / (PINCH_FAR - PINCH_CLOSE))
    reach = float(np.mean([np.linalg.norm(scaled[i] - scaled[WRIST]) for i in FINGER_TIPS])) / palm_size
    openness = _clamp01((reach - OPEN_MIN) / (OPEN_MAX - OPEN_MIN))
    palm = p[list(PALM_POINTS)].mean(axis=0)
    return {
        "scale": round(palm_size, 5),  # apparent palm size / frame height: depth proxy
        "pinch": round(pinch, 4),
        "openness": round(openness, 4),
        "tip": [round(float(p[INDEX_TIP][0]), 5), round(float(p[INDEX_TIP][1]), 5)],
        "palm": [round(float(palm[0]), 5), round(float(palm[1]), 5)],
    }


class VisionEngine:
    """Face + hand landmarkers in VIDEO mode. Not thread-safe: use from one worker thread."""

    def __init__(self, models_dir: Path = MODELS_DIR, num_hands: int = 2,
                 min_conf: float = 0.5) -> None:
        from mediapipe.tasks.python import BaseOptions, vision

        if not models_available(models_dir):
            raise FileNotFoundError(
                f"MediaPipe models missing in {models_dir}; run `uv run aura-engine fetch-models`"
            )
        mode = vision.RunningMode.VIDEO
        self._face = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(models_dir / FACE_MODEL)),
                running_mode=mode,
                num_faces=1,
                min_face_detection_confidence=min_conf,
                min_face_presence_confidence=min_conf,
                min_tracking_confidence=min_conf,
                output_face_blendshapes=False,
                output_facial_transformation_matrixes=True,
            )
        )
        self._hands = vision.HandLandmarker.create_from_options(
            vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(models_dir / HAND_MODEL)),
                running_mode=mode,
                num_hands=num_hands,
                min_hand_detection_confidence=min_conf,
                min_hand_presence_confidence=min_conf,
                min_tracking_confidence=min_conf,
            )
        )
        self._last_ts = -1

    def process(self, rgb: np.ndarray, ts_ms: int) -> dict[str, Any]:
        """Return {"face"?: {...}, "hands"?: [...]} for one mirrored RGB frame."""
        import mediapipe as mp

        ts_ms = max(int(ts_ms), self._last_ts + 1)  # VIDEO mode needs increasing timestamps
        self._last_ts = ts_ms
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        h, w = rgb.shape[:2]
        out: dict[str, Any] = {}
        face_res = self._face.detect_for_video(image, ts_ms)
        if face_res.face_landmarks:
            lm = face_res.face_landmarks[0]
            nose = lm[NOSE_TIP]
            if face_res.facial_transformation_matrixes:
                yaw, pitch, roll = euler_from_matrix(face_res.facial_transformation_matrixes[0])
            else:
                yaw = pitch = roll = 0.0
            # The landmarker reports no face score; presence passed min_conf, so
            # confidence reflects how much of the face is inside the frame.
            inside = sum(1 for p in lm if 0.0 <= p.x <= 1.0 and 0.0 <= p.y <= 1.0) / len(lm)
            out["face"] = {
                "yaw": round(yaw, 5), "pitch": round(pitch, 5), "roll": round(roll, 5),
                "nose": [round(float(nose.x), 5), round(float(nose.y), 5)],
                "conf": round(inside, 3),
            }
        hand_res = self._hands.detect_for_video(image, ts_ms)
        hands = []
        for lms, handed in zip(hand_res.hand_landmarks, hand_res.handedness):
            pts = np.array([[p.x, p.y] for p in lms])
            feat = hand_features(pts, w / h)
            cat = handed[0]
            hands.append({"side": "L" if cat.category_name == "Left" else "R", **feat,
                          "conf": round(float(cat.score), 3)})
        if hands:
            out["hands"] = hands
        return out

    def close(self) -> None:
        self._face.close()
        self._hands.close()
