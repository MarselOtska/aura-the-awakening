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
        assert set(h) == {"side", "pinch", "openness", "tip", "palm", "conf"}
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
