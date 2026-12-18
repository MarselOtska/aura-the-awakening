import ipaddress
import math

import numpy as np
import pytest
from cryptography import x509

from aura_engine.netutil import ensure_cert
from aura_engine.vision import MODELS_DIR, euler_from_matrix, hand_features, models_available


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def test_euler_identity_and_single_axes():
    assert euler_from_matrix(np.eye(4)) == pytest.approx((0, 0, 0))
    assert euler_from_matrix(rot_y(0.3))[0] == pytest.approx(0.3)
    # rotating forward (+z) towards +y means looking up
    assert euler_from_matrix(rot_x(-0.2))[1] == pytest.approx(0.2)
    assert euler_from_matrix(rot_z(0.25))[2] == pytest.approx(0.25)


def _hand(spread: float, pinch_gap: float) -> np.ndarray:
    pts = np.zeros((21, 2))
    pts[0] = [0.5, 0.8]  # wrist
    pts[9] = [0.5, 0.65]  # middle mcp -> palm size 0.15
    pts[5], pts[13], pts[17] = [0.46, 0.66], [0.54, 0.66], [0.58, 0.68]
    for tip, x in zip((8, 12, 16, 20), (0.45, 0.5, 0.55, 0.6)):
        pts[tip] = [x, 0.8 - 0.15 * spread]
    pts[4] = pts[8] + [pinch_gap * 0.15, 0]
    return pts


def test_hand_features_open_vs_fist_and_pinch():
    open_hand = hand_features(_hand(spread=2.0, pinch_gap=1.0), 1.0)
    fist = hand_features(_hand(spread=1.0, pinch_gap=0.6), 1.0)
    pinched = hand_features(_hand(spread=1.6, pinch_gap=0.1), 1.0)
    assert open_hand["openness"] > 0.9 and fist["openness"] < 0.1
    assert pinched["pinch"] == 1.0 and open_hand["pinch"] < 0.2
    assert open_hand["tip"] == pytest.approx([0.45, 0.5])
    assert 0 <= open_hand["palm"][0] <= 1


def test_hand_features_scale_invariant():
    a = hand_features(_hand(1.6, 0.4), 1.0)
    small = _hand(1.6, 0.4)
    small = (small - small[0]) * 0.5 + small[0]
    b = hand_features(small, 1.0)
    assert a["pinch"] == pytest.approx(b["pinch"], abs=1e-3)
    assert a["openness"] == pytest.approx(b["openness"], abs=1e-3)


@pytest.mark.skipif(not models_available() or not (MODELS_DIR / "sample_portrait.jpg").is_file(),
                    reason="models or sample images not downloaded")
def test_real_mediapipe_on_sample_images():
    import cv2

    from aura_engine.vision import VisionEngine

    eng = VisionEngine()
    try:
        bgr = cv2.imread(str(MODELS_DIR / "sample_portrait.jpg"))
        rgb = cv2.cvtColor(cv2.flip(bgr, 1), cv2.COLOR_BGR2RGB)
        res = eng.process(rgb, 0)
        f = res["face"]
        assert set(f) == {"yaw", "pitch", "roll", "nose", "conf"}  # no blendshapes, no mesh
        assert abs(f["yaw"]) < 0.35 and 0 <= f["nose"][0] <= 1
        bgr = cv2.imread(str(MODELS_DIR / "sample_thumb_up.jpg"))
        res = eng.process(cv2.cvtColor(cv2.flip(bgr, 1), cv2.COLOR_BGR2RGB), 33)
        h = res["hands"][0]
        assert set(h) == {"side", "pinch", "openness", "tip", "palm", "conf", "scale"}
        assert h["openness"] < 0.4  # thumbs-up is a closed hand
    finally:
        eng.close()


def test_self_signed_cert_san(tmp_path):
    cert_path, key_path = ensure_cert(tmp_path, ip="192.168.7.9")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in san.get_values_for_type(x509.DNSName)
    ips = san.get_values_for_type(x509.IPAddress)
    assert ipaddress.ip_address("127.0.0.1") in ips and ipaddress.ip_address("192.168.7.9") in ips
    assert (key_path.stat().st_mode & 0o777) == 0o600
    again, _ = ensure_cert(tmp_path, ip="192.168.7.9")
    assert again.read_bytes() == cert_path.read_bytes()  # reused while IP unchanged
    ensure_cert(tmp_path, ip="10.0.0.5")
    cert2 = x509.load_pem_x509_certificate(cert_path.read_bytes())
    assert cert2.serial_number != cert.serial_number


# ---------------------------------------------------------------- head pose sign, real images
#
# The input to the engine is the mirrored selfie frame, so these tests treat each image as
# that frame. Convention under test: yaw > 0 == nose right of the face centre on screen
# (turned towards screen right); roll > 0 == counter-clockwise on screen.
# Pitch: 2D warps of a frontal photo do not move the nose against the eye line in a
# controlled way (measured: non-monotonic), so pitch sign is covered by the matrix test
# above and here only checked to be stable under a horizontal flip.

needs_face = pytest.mark.skipif(
    not models_available() or not (MODELS_DIR / "sample_portrait.jpg").is_file(),
    reason="MediaPipe models or sample_portrait.jpg missing: run `uv run aura-engine fetch-models`",
)


def _portrait_rgb():
    import cv2

    return cv2.cvtColor(cv2.imread(str(MODELS_DIR / "sample_portrait.jpg")), cv2.COLOR_BGR2RGB)


def _pose_and_cues(rgb):
    """(yaw, pitch, roll) in degrees via the engine's euler_from_matrix, plus geometric cues."""
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    opts = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(MODELS_DIR / "face_landmarker.task")),
        output_facial_transformation_matrixes=True,
    )
    with vision.FaceLandmarker.create_from_options(opts) as lmk:
        res = lmk.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    lm = res.face_landmarks[0]
    yaw, pitch, roll = (math.degrees(a) for a in euler_from_matrix(res.facial_transformation_matrixes[0]))
    left, right = lm[234], lm[454]  # face edges
    nose_dx = (lm[1].x - (left.x + right.x) / 2) / abs(right.x - left.x)
    eye_tilt = math.degrees(math.atan2(lm[263].y - lm[33].y, lm[263].x - lm[33].x))  # image y down
    return {"yaw": yaw, "pitch": pitch, "roll": roll, "nose_dx": nose_dx, "eye_tilt": eye_tilt}


def _remap_x(img, gamma, x0, x1):
    """Nonlinear horizontal warp of the face band: moves the nose against the face edges."""
    import cv2

    h, w = img.shape[:2]
    xs = np.arange(w, dtype=np.float32)
    u = np.clip((xs - x0) / (x1 - x0), 0, 1)
    src = np.where((xs >= x0) & (xs <= x1), x0 + (x1 - x0) * u**gamma, xs).astype(np.float32)
    mx = np.tile(src, (h, 1))
    my = np.tile(np.arange(h, dtype=np.float32)[:, None], (1, w))
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR)


@needs_face
def test_pose_flip_inverts_yaw_and_roll_keeps_pitch():
    rgb = _portrait_rgb()
    a, b = _pose_and_cues(rgb), _pose_and_cues(np.ascontiguousarray(rgb[:, ::-1]))
    assert a["yaw"] * b["yaw"] < 0 and a["nose_dx"] * b["nose_dx"] < 0
    assert a["roll"] * b["roll"] < 0
    assert abs(a["pitch"] - b["pitch"]) < 3.0


@needs_face
@pytest.mark.parametrize("gamma", [0.7, 1.0, 1.4])
def test_yaw_sign_matches_nose_offset(gamma):
    rgb = _portrait_rgb()
    w = rgb.shape[1]
    img = rgb if gamma == 1.0 else _remap_x(rgb, gamma, w * 0.25, w * 0.75)
    p = _pose_and_cues(img)
    assert abs(p["nose_dx"]) > 0.01
    assert math.copysign(1, p["yaw"]) == math.copysign(1, p["nose_dx"])


@needs_face
def test_yaw_tracks_synthetic_turn_monotonically():
    rgb = _portrait_rgb()
    w = rgb.shape[1]
    left = _pose_and_cues(_remap_x(rgb, 0.7, w * 0.25, w * 0.75))
    right = _pose_and_cues(_remap_x(rgb, 1.4, w * 0.25, w * 0.75))
    assert right["nose_dx"] > left["nose_dx"]
    assert right["yaw"] - left["yaw"] > 4.0


@needs_face
def test_roll_positive_is_counter_clockwise_on_screen():
    import cv2

    rgb = _portrait_rgb()
    h, w = rgb.shape[:2]
    base = _pose_and_cues(rgb)
    rotated = cv2.warpAffine(rgb, cv2.getRotationMatrix2D((w / 2, h / 3), 10, 1.0), (w, h))  # +10 = CCW
    p = _pose_and_cues(rotated)
    assert p["eye_tilt"] < base["eye_tilt"] - 5  # right eye rises on screen
    assert 6.0 < p["roll"] - base["roll"] < 14.0


@needs_face
def test_engine_output_uses_same_convention():
    from aura_engine.vision import VisionEngine

    rgb = _portrait_rgb()
    w = rgb.shape[1]
    for gamma in (0.7, 1.4):
        img = _remap_x(rgb, gamma, w * 0.25, w * 0.75)
        eng = VisionEngine()
        try:
            yaw = eng.process(img, 0)["face"]["yaw"]
        finally:
            eng.close()
        assert math.copysign(1, yaw) == math.copysign(1, _pose_and_cues(img)["nose_dx"])
