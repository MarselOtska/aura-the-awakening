import threading
import time

import numpy as np

from aura_engine.pipeline import CameraSource, camera_help, probe_cameras


class FakeDevice:
    """A webcam that can be (un)plugged, or open without ever delivering frames."""

    def __init__(self, plugged=True, frames=True):
        self.plugged, self.frames = plugged, frames
        self.opens = 0
        self.released = 0

    def factory(self, index):
        self.opens += 1
        self.last = FakeCapture(self, opened=self.plugged)
        return self.last


class FakeCapture:
    def __init__(self, dev, opened):
        self.dev, self.opened = dev, opened
        self.props = {}

    def isOpened(self):  # noqa: N802
        return self.opened

    def read(self):
        time.sleep(0.002)
        if self.opened and self.dev.plugged and self.dev.frames:
            return True, np.zeros((4, 4, 3), np.uint8)
        return False, None

    def set(self, prop, value):
        self.props[prop] = value
        return True

    def release(self):
        self.dev.released += 1
        self.opened = False


def make(dev, submit=None, statuses=None, **kw):
    statuses = statuses if statuses is not None else []
    params = dict(factory=dev.factory, convert=lambda f: f, open_timeout_s=0.2, stall_s=0.1,
                  backoff_s=(0.02, 0.05), on_status=statuses.append)
    params.update(kw)
    return CameraSource(submit or (lambda img, t: None), 0, 320, 240, **params)


def test_open_fails_when_device_missing():
    dev = FakeDevice(plugged=False)
    assert make(dev).start() is False


def test_open_fails_when_no_frame_within_timeout():
    dev = FakeDevice(frames=False)
    src = make(dev)
    t0 = time.monotonic()
    assert src.start() is False
    assert 0.15 < time.monotonic() - t0 < 1.0
    assert dev.released == 1


def test_width_height_applied_and_frames_flow():
    dev = FakeDevice()
    got = []
    src = make(dev, submit=lambda img, t: got.append(t))
    assert src.start()
    time.sleep(0.05)
    src.stop()
    assert len(got) > 5
    assert dev.last.props == {3: 320, 4: 240}  # CAP_PROP_FRAME_WIDTH / HEIGHT


def test_unplug_mid_run_reports_lost_then_recovers_without_restart():
    dev = FakeDevice()
    statuses: list[str] = []
    frames = []
    src = make(dev, submit=lambda img, t: frames.append(t), statuses=statuses)
    assert src.start()
    time.sleep(0.05)
    dev.plugged = False
    deadline = time.monotonic() + 2
    while "lost" not in statuses and time.monotonic() < deadline:
        time.sleep(0.01)
    assert statuses == ["ok", "lost"]
    time.sleep(0.15)  # several reconnect attempts fail while unplugged
    opens_while_unplugged = dev.opens
    assert opens_while_unplugged >= 3
    n_before = len(frames)
    dev.plugged = True
    deadline = time.monotonic() + 2
    while statuses[-1] != "ok" and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)
    src.stop()
    assert statuses == ["ok", "lost", "ok"]
    assert src.reconnects == 1
    assert len(frames) > n_before + 3


def test_unplug_drives_gesture_tracking_lost():
    from aura_engine.gestures import GestureEngine

    eng = GestureEngine()
    t = 0.0
    hand = {"side": "R", "pinch": 0.95, "openness": 0.9, "tip": [0.5, 0.5], "palm": [0.5, 0.6], "conf": 0.9}
    for _ in range(15):
        eng.update({"face": {"yaw": 0, "pitch": 0, "roll": 0, "nose": [0.5, 0.5], "conf": 0.9}, "hands": [hand]}, t)
        t += 33
    assert eng.pinching
    out = eng.force_lost(t)
    states = {(a["source"], a["state"]) for a in out if a["kind"] == "tracking"}
    assert ("head", "lost") in states and ("hand", "lost") in states
    assert {"kind": "select", "phase": "end", "source": "hand"} in out
    assert eng.force_lost(t + 10) == []  # idempotent


def test_stop_while_reconnecting_returns_quickly():
    dev = FakeDevice()
    src = make(dev, backoff_s=(0.05,))
    assert src.start()
    dev.plugged = False
    time.sleep(0.3)
    t0 = time.monotonic()
    src.stop()
    assert time.monotonic() - t0 < 1.0
    assert not any(t.name == "aura-capture" and t.is_alive() for t in threading.enumerate())


def test_probe_and_help_message():
    devices = {1: FakeDevice(), 3: FakeDevice()}

    def factory(i):
        return devices.get(i, FakeDevice(plugged=False)).factory(i)

    assert probe_cameras(4, factory) == [1, 3]
    msg = camera_help(0, [1, 3], platform="darwin")
    assert "System Settings > Privacy & Security > Camera" in msg
    assert "restart" in msg and "[1, 3]" in msg and "--index 1" in msg
    assert "Privacy" not in camera_help(0, [], platform="linux")
