import math
import time

import numpy as np
import pytest

from aura_engine.gestures import (
    GestureConfig,
    GestureEngine,
    Hysteresis,
    OneEuroFilter,
    TrackingMonitor,
    map_axis,
)

DT = 1000.0 / 30.0


def hand(pinch=0.1, openness=0.9, tip=(0.5, 0.5), palm=(0.5, 0.6), conf=0.9, scale=0.2):
    return {"side": "R", "pinch": pinch, "openness": openness, "tip": list(tip), "palm": list(palm),
            "conf": conf, "scale": scale}


def face(yaw_deg=0.0, pitch_deg=0.0, conf=0.95):
    return {"yaw": math.radians(yaw_deg), "pitch": math.radians(pitch_deg), "roll": 0.0, "nose": [0.5, 0.5], "conf": conf}


def run(engine, samples, t0=0.0):
    """samples: iterable of sample dicts at 30 Hz. Returns [(t, action)]."""
    out = []
    t = t0
    for s in samples:
        for a in engine.update(s, t):
            out.append((t, a))
        t += DT
    return out, t


def kinds(actions, kind, **match):
    return [a for _, a in actions if a["kind"] == kind and all(a.get(k) == v for k, v in match.items())]


def acquire(engine, sample, frames=10):
    acts, t = run(engine, [sample] * frames)
    return acts, t


# ---------------------------------------------------------------- One Euro


def test_one_euro_constant_input_is_fixed_point():
    f = OneEuroFilter(1.0, 0.5)
    for i in range(100):
        assert f(3.25, i / 30) == pytest.approx(3.25)


def test_one_euro_reduces_jitter_variance():
    rng = np.random.default_rng(0)
    noisy = 0.5 + rng.normal(0, 0.02, 600)
    f = OneEuroFilter(1.0, 0.0)
    out = np.array([f(v, i / 60) for i, v in enumerate(noisy)])
    assert out[60:].std() < noisy[60:].std() * 0.4


def test_one_euro_beta_reduces_lag_on_fast_motion():
    ramp = [i * 0.05 for i in range(60)]  # 1.5 units/s at 30 Hz
    slow, fast = OneEuroFilter(1.0, 0.0), OneEuroFilter(1.0, 2.0)
    lag_slow = ramp[-1] - [slow(v, i / 30) for i, v in enumerate(ramp)][-1]
    lag_fast = ramp[-1] - [fast(v, i / 30) for i, v in enumerate(ramp)][-1]
    assert 0 < lag_fast < lag_slow * 0.5


def test_one_euro_output_bounded_by_input_range_on_step():
    f = OneEuroFilter(1.0, 0.1)
    vals = [f(0.0 if i < 10 else 1.0, i / 30) for i in range(80)]
    assert min(vals) >= 0.0 and max(vals) <= 1.0
    assert vals == sorted(vals)  # monotone response, no overshoot
    assert vals[-1] > 0.99


def test_one_euro_deterministic_and_ignores_non_increasing_time():
    a, b = OneEuroFilter(1.2, 0.3), OneEuroFilter(1.2, 0.3)
    seq = [(math.sin(i / 7), i / 30) for i in range(50)]
    assert [a(x, t) for x, t in seq] == [b(x, t) for x, t in seq]
    last = a.value
    assert a(99.0, seq[-1][1]) == last  # same timestamp: no update


def test_one_euro_rejects_bad_params():
    with pytest.raises(ValueError):
        OneEuroFilter(0.0)


# ---------------------------------------------------------------- primitives


def test_hysteresis_latch():
    h = Hysteresis(0.75, 0.55)
    seq = [0.5, 0.74, 0.75, 0.7, 0.56, 0.55, 0.6, 0.74, 0.76]
    states = []
    for v in seq:
        h.active = h.wants(v)
        states.append(h.active)
    assert states == [False, False, True, True, True, False, False, False, True]


def test_map_axis_dead_zone_and_saturation():
    assert map_axis(1.9, 2, 20) == 0.0
    assert map_axis(-1.9, 2, 20) == 0.0
    assert map_axis(20, 2, 20) == 1.0
    assert map_axis(-35, 2, 20) == -1.0
    assert map_axis(11, 2, 20) == pytest.approx(0.5)
    assert map_axis(2.0001, 2, 20) == pytest.approx(0.0, abs=1e-4)  # continuous at the edge


def test_tracking_monitor_timeline():
    m = TrackingMonitor(150, 600, 200)
    assert m.observe(True, 0) == []
    assert m.observe(True, 199) == []
    assert m.observe(True, 200) == ["ok"]
    assert m.observe(False, 300) == []
    assert m.observe(False, 349) == []
    assert m.observe(False, 350) == ["degraded"]
    assert m.advance(799) == []
    assert m.advance(800) == ["lost"]
    assert m.observe(True, 900) == []
    assert m.observe(False, 950) == []  # re-acquire hold broken by a bad sample
    assert m.observe(True, 1000) == []
    assert m.observe(True, 1199) == []
    assert m.observe(True, 1200) == ["ok"]


# ---------------------------------------------------------------- pinch


def test_pinch_hysteresis_select_start_and_end():
    eng = GestureEngine()
    acts, t = acquire(eng, {"hands": [hand(pinch=0.1)]})
    assert kinds(acts, "tracking", source="hand", state="ok")
    seq = [0.1] * 3 + [0.95] * 12 + [0.62] * 15 + [0.1] * 15
    acts, _ = run(eng, [{"hands": [hand(pinch=p)]} for p in seq], t)
    sel = kinds(acts, "select", source="hand")
    assert [a["phase"] for a in sel] == ["start", "end"]
    # 0.62 sits between exit (0.55) and enter (0.75): the pinch must be held through it
    start_t = next(tt for tt, a in acts if a["kind"] == "select" and a["phase"] == "start")
    end_t = next(tt for tt, a in acts if a["kind"] == "select" and a["phase"] == "end")
    assert end_t - start_t > 15 * DT


def test_pinch_hovering_between_thresholds_never_fires():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(pinch=0.65)]})
    rng = np.random.default_rng(3)
    seq = [{"hands": [hand(pinch=float(0.65 + rng.uniform(-0.08, 0.08)))]} for _ in range(300)]
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "select") == []


def test_pinch_debounce_min_interval():
    eng = GestureEngine(GestureConfig(scalar_min_cutoff=1000.0))  # no smoothing: isolate debounce
    _, t = acquire(eng, {"hands": [hand(pinch=0.1)]})
    # flip every frame (33 ms) - faster than the 150 ms debounce
    seq = [{"hands": [hand(pinch=0.95 if i % 2 == 0 else 0.1)]} for i in range(30)]
    acts, _ = run(eng, seq, t)
    times = [tt for tt, a in acts if a["kind"] == "select"]
    assert len(times) >= 2
    assert all(b - a >= 150 for a, b in zip(times, times[1:]))
    phases = [a["phase"] for _, a in acts if a["kind"] == "select"]
    assert all(p != q for p, q in zip(phases, phases[1:]))  # strictly alternating


# ---------------------------------------------------------------- grab and push


def test_fist_grab_start_move_end():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.9)]})
    seq = [{"hands": [hand(openness=0.05, palm=(0.5 + i * 0.01, 0.6))]} for i in range(20)]
    seq += [{"hands": [hand(openness=0.9)]} for _ in range(15)]
    acts, _ = run(eng, seq, t)
    grabs = kinds(acts, "grab")
    phases = [g["phase"] for g in grabs]
    assert phases[0] == "start" and phases[-1] == "end"
    assert "move" in phases
    assert all(-1 <= g["x"] <= 1 and -1 <= g["y"] <= 1 for g in grabs)
    assert kinds(acts, "select") == []  # a fist is not a pinch


# thrust: hand relaxed, then opens fast while moving towards the camera (palm grows on screen)
THRUST_OPEN = [0.3, 0.3, 0.3, 0.3, 0.6, 0.95, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
THRUST_SCALE = [0.2, 0.2, 0.2, 0.2, 0.23, 0.26, 0.28, 0.29, 0.29, 0.29, 0.29, 0.29]


def test_open_palm_push_fires_once_per_thrust():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.3)]})
    seq = [{"hands": [hand(openness=o, scale=s)]} for o, s in zip(THRUST_OPEN, THRUST_SCALE)]
    # pull back between thrusts so the palm shrinks again
    back = [{"hands": [hand(openness=0.3, scale=0.2)]}] * 4
    acts, _ = run(eng, seq + back + seq, t)
    pushes = kinds(acts, "push")
    assert len(pushes) == 2
    assert all(0 < p["strength"] <= 1 for p in pushes)


def test_opening_in_place_is_not_a_push():
    """False positive guard: same fast opening, but the palm does not grow (no approach)."""
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.3)]})
    rng = np.random.default_rng(2)
    seq = [{"hands": [hand(openness=o, scale=float(0.2 + rng.normal(0, 0.004)))]} for o in THRUST_OPEN * 3]
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "push") == []


def test_approach_without_opening_is_not_a_push():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.95)]})
    seq = [{"hands": [hand(openness=0.95, scale=s)]} for s in THRUST_SCALE * 2]
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "push") == []


def test_push_requires_scale_field():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.3)]})
    seq = []
    for o in THRUST_OPEN:
        h = hand(openness=o)
        del h["scale"]
        seq.append({"hands": [h]})
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "push") == []


def test_slow_opening_is_not_a_push():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(openness=0.3)]})
    seq = [{"hands": [hand(openness=0.3 + 0.7 * i / 90)]} for i in range(91)]  # 3 s ramp
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "push") == []


# ---------------------------------------------------------------- head aim and dwell


def test_head_aim_mapping_comfort_range():
    eng = GestureEngine()
    acts, t = acquire(eng, {"face": face(20, 0)}, frames=60)
    aims = kinds(acts, "aim", source="head")
    assert aims[-1]["x"] == pytest.approx(1.0, abs=0.02)
    acts, _ = run(eng, [{"face": face(-10, 7.5)}] * 90, t)
    last = kinds(acts, "aim", source="head")[-1]
    assert last["x"] == pytest.approx(-(8 / 18), abs=0.02)
    assert last["y"] == pytest.approx(5.5 / 13, abs=0.02)


def test_head_jitter_in_dead_zone_emits_nothing_discrete():
    eng = GestureEngine()
    rng = np.random.default_rng(11)
    seq = [{"face": face(float(rng.normal(0, 0.8)), float(rng.normal(0, 0.8)))} for _ in range(300)]
    acts, _ = run(eng, seq)
    assert [a for _, a in acts if a["kind"] not in ("aim", "tracking")] == []
    aims = kinds(acts, "aim", source="head")
    assert len(aims) <= 3
    assert all(abs(a["x"]) < 0.05 and abs(a["y"]) < 0.05 for a in aims)


def test_dwell_select_after_800ms_once():
    eng = GestureEngine()
    acts, t = run(eng, [{"face": face(12, 0)}] * 60)  # 2 s steady off-centre
    sel = [(tt, a) for tt, a in acts if a["kind"] == "select" and a["source"] == "head"]
    assert [a["phase"] for _, a in sel] == ["start", "end"]
    ok_t = next(tt for tt, a in acts if a["kind"] == "tracking" and a["state"] == "ok")
    assert sel[0][0] - ok_t >= 800 - DT
    acts, t = run(eng, [{"face": face(12, 0)}] * 60, t)
    assert kinds(acts, "select") == []  # must leave and come back to fire again
    acts, t = run(eng, [{"face": face(-12, 0)}] * 60, t)
    assert len(kinds(acts, "select", phase="start")) == 1


def test_no_dwell_at_neutral_centre():
    eng = GestureEngine()
    acts, _ = run(eng, [{"face": face(0, 0)}] * 120)
    assert kinds(acts, "select") == []


# ---------------------------------------------------------------- tracking loss


def test_tracking_loss_and_recovery_freezes_aim():
    eng = GestureEngine()
    acts, t = acquire(eng, {"face": face(10, 0)}, frames=30)
    frozen = eng.head_aim
    # low confidence for 1 s: degraded at 150 ms, lost at 600 ms
    low = [{"face": face(-15, 0, conf=0.2)}] * 30
    acts, t = run(eng, low, t)
    states = [a["state"] for a in kinds(acts, "tracking", source="head")]
    assert states == ["degraded", "lost"]
    assert kinds(acts, "aim", source="head") == []  # aim frozen
    assert eng.head_aim == frozen
    deg_t = next(tt for tt, a in acts if a.get("state") == "degraded")
    lost_t = next(tt for tt, a in acts if a.get("state") == "lost")
    assert 150 <= deg_t - (t - 30 * DT) + DT <= 150 + 2 * DT
    assert lost_t - deg_t == pytest.approx(450, abs=DT + 1)
    # recovery needs a 200 ms hold before aim resumes
    acts, t = run(eng, [{"face": face(-15, 0)}] * 12, t)
    ok_t = next(tt for tt, a in acts if a["kind"] == "tracking")
    first_aim_t = next(tt for tt, a in acts if a["kind"] == "aim")
    assert first_aim_t >= ok_t and ok_t - (t - 12 * DT) >= 200 - 1


def test_tick_detects_loss_without_samples_and_releases_held_inputs():
    eng = GestureEngine()
    _, t = acquire(eng, {"hands": [hand(pinch=0.1)]})
    acts, t = run(eng, [{"hands": [hand(pinch=0.95)]}] * 10, t)
    assert eng.pinching
    out = eng.tick(t + 200) + eng.tick(t + 700)
    assert [a["state"] for a in out if a["kind"] == "tracking"] == ["degraded", "lost"]
    assert {"kind": "select", "phase": "end", "source": "hand"} in out
    assert not eng.pinching


def test_brief_dropout_does_not_degrade():
    eng = GestureEngine()
    _, t = acquire(eng, {"face": face(5, 0)})
    seq = [{"face": face(5, 0)}, {}, {}, {"face": face(5, 0)}] * 10  # 66 ms gaps
    acts, _ = run(eng, seq, t)
    assert kinds(acts, "tracking") == []


def test_actions_match_protocol_shape():
    eng = GestureEngine()
    seq = [{"face": face(12, 3), "hands": [hand(pinch=0.95 if i > 20 else 0.1)]} for i in range(60)]
    acts, _ = run(eng, seq)
    allowed = {
        "aim": {"kind", "x", "y", "source", "conf"},
        "select": {"kind", "phase", "source"},
        "grab": {"kind", "phase", "x", "y", "z", "source"},
        "push": {"kind", "strength", "source"},
        "tracking": {"kind", "state", "source"},
    }
    assert acts
    for _, a in acts:
        assert set(a) == allowed[a["kind"]]
        assert a["source"] in ("head", "hand")


def test_deterministic_output():
    rng = np.random.default_rng(5)
    seq = [{"face": face(float(rng.normal(0, 10)), 0), "hands": [hand(pinch=float(rng.uniform()))]} for _ in range(200)]
    a, _ = run(GestureEngine(), seq)
    b, _ = run(GestureEngine(), seq)
    assert a == b


def test_gesture_latency_under_2ms():
    eng = GestureEngine()
    rng = np.random.default_rng(9)
    worst = []
    t = 0.0
    for _ in range(3000):
        s = {"face": face(float(rng.normal(0, 8)), float(rng.normal(0, 5))),
             "hands": [hand(pinch=float(rng.uniform()), openness=float(rng.uniform()))]}
        t0 = time.perf_counter()
        eng.update(s, t)
        worst.append(time.perf_counter() - t0)
        t += DT
    worst.sort()
    assert worst[int(len(worst) * 0.99)] < 0.002
    assert worst[len(worst) // 2] < 0.0005
