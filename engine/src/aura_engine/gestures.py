"""Deterministic gesture interpretation: landmark samples in, GameAction dicts out.

Pure: no I/O, no wall clock. Time is passed in (milliseconds, monotonic). The same
sample sequence always yields the same actions, which keeps it unit-testable.

Input sample shape is the PROTOCOL `landmarks` message body:
    {"face": {yaw, pitch, roll (radians), nose: [x, y], conf},
     "hands": [{side, pinch, openness, tip: [x, y], palm: [x, y], conf}]}
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

GameAction = dict[str, Any]
TrackState = Literal["ok", "degraded", "lost"]


# --------------------------------------------------------------------------- filters


def _alpha(cutoff_hz: float, dt_s: float) -> float:
    tau = 1.0 / (2.0 * math.pi * cutoff_hz)
    return 1.0 / (1.0 + tau / dt_s)


class OneEuroFilter:
    """Casiez et al. 2012. Low lag on fast motion, strong smoothing when still."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0) -> None:
        if min_cutoff <= 0 or d_cutoff <= 0 or beta < 0:
            raise ValueError("cutoffs must be > 0 and beta >= 0")
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.reset()

    def reset(self) -> None:
        self._t: float | None = None
        self._x = 0.0
        self._dx = 0.0

    @property
    def value(self) -> float | None:
        return None if self._t is None else self._x

    def __call__(self, x: float, t_s: float) -> float:
        if self._t is None:
            self._t, self._x, self._dx = t_s, x, 0.0
            return x
        dt = t_s - self._t
        if dt <= 0:
            return self._x
        dx = (x - self._x) / dt
        self._dx += _alpha(self.d_cutoff, dt) * (dx - self._dx)
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        self._x += _alpha(cutoff, dt) * (x - self._x)
        self._t = t_s
        return self._x


class Hysteresis:
    """Boolean latch: turns on at value >= enter, off at value <= exit (exit < enter)."""

    def __init__(self, enter: float, exit: float) -> None:
        if not exit < enter:
            raise ValueError("exit must be below enter")
        self.enter, self.exit = enter, exit
        self.active = False

    def wants(self, value: float) -> bool:
        """State the latch would take for `value`; commit by assigning `active`."""
        return value > self.exit if self.active else value >= self.enter


# ------------------------------------------------------------------------- tracking


class TrackingMonitor:
    """ok -> degraded after `degrade_ms` without good samples -> lost after `lose_ms`.
    Recovery requires `reacquire_ms` of continuous good samples."""

    def __init__(self, degrade_ms: float, lose_ms: float, reacquire_ms: float) -> None:
        self.degrade_ms, self.lose_ms, self.reacquire_ms = degrade_ms, lose_ms, reacquire_ms
        self.state: TrackState = "lost"
        self._last_good: float | None = None
        self._good_since: float | None = None

    def observe(self, good: bool, t_ms: float) -> list[TrackState]:
        changes: list[TrackState] = []
        if good:
            self._last_good = t_ms
            if self.state != "ok":
                if self._good_since is None:
                    self._good_since = t_ms
                if t_ms - self._good_since >= self.reacquire_ms:
                    self.state = "ok"
                    self._good_since = None
                    changes.append("ok")
            return changes
        self._good_since = None
        return changes + self.advance(t_ms)

    def advance(self, t_ms: float) -> list[TrackState]:
        """Time passes without a good sample."""
        changes: list[TrackState] = []
        if self._last_good is None:
            return changes
        gap = t_ms - self._last_good
        if self.state == "ok" and gap >= self.degrade_ms:
            self.state = "degraded"
            changes.append("degraded")
        if self.state == "degraded" and gap >= self.lose_ms:
            self.state = "lost"
            changes.append("lost")
        return changes


# ------------------------------------------------------------------------- config


@dataclass(frozen=True)
class GestureConfig:
    min_conf: float = 0.5
    degrade_ms: float = 150.0
    lose_ms: float = 600.0
    reacquire_ms: float = 200.0
    debounce_ms: float = 150.0
    # pinch (0..1, 1 = touching)
    pinch_enter: float = 0.75
    pinch_exit: float = 0.55
    # fist grab on openness (0 = fist)
    grab_enter: float = 0.25
    grab_exit: float = 0.45
    # open palm push: openness rising fast into an open hand
    push_open: float = 0.8
    push_rearm: float = 0.5
    push_min_rate: float = 3.0  # openness units per second
    push_full_rate: float = 8.0
    # ...and the palm must grow on screen (hand moving towards the camera): depth proxy
    push_min_growth: float = 0.15  # apparent palm scale vs the minimum in the window
    push_window_ms: float = 250.0
    # head aim
    yaw_range_deg: float = 20.0
    pitch_range_deg: float = 15.0
    dead_zone_deg: float = 2.0
    neutral_yaw_deg: float = 0.0
    neutral_pitch_deg: float = 0.0
    aim_epsilon: float = 0.002
    # dwell select on head aim
    dwell_ms: float = 800.0
    dwell_radius: float = 0.08
    dwell_min_offset: float = 0.1  # ignore dwelling at the neutral centre
    # filters
    head_min_cutoff: float = 1.0
    head_beta: float = 0.05
    hand_min_cutoff: float = 1.5
    hand_beta: float = 0.8
    scalar_min_cutoff: float = 4.0


def _clamp(v: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def map_axis(angle_deg: float, dead_zone_deg: float, range_deg: float) -> float:
    """Map an angle to -1..1 with a dead zone and saturation at +-range (continuous)."""
    mag = abs(angle_deg) - dead_zone_deg
    if mag <= 0:
        return 0.0
    return math.copysign(min(1.0, mag / (range_deg - dead_zone_deg)), angle_deg)


@dataclass
class _Debounce:
    interval_ms: float
    last: dict[str, float] = field(default_factory=dict)

    def allow(self, key: str, t_ms: float) -> bool:
        prev = self.last.get(key)
        if prev is not None and t_ms - prev < self.interval_ms:
            return False
        self.last[key] = t_ms
        return True


# ------------------------------------------------------------------------- engine


class GestureEngine:
    def __init__(self, config: GestureConfig | None = None) -> None:
        self.cfg = c = config or GestureConfig()
        self.head_track = TrackingMonitor(c.degrade_ms, c.lose_ms, c.reacquire_ms)
        self.hand_track = TrackingMonitor(c.degrade_ms, c.lose_ms, c.reacquire_ms)
        self._debounce = _Debounce(c.debounce_ms)
        self._yaw = OneEuroFilter(c.head_min_cutoff, c.head_beta)
        self._pitch = OneEuroFilter(c.head_min_cutoff, c.head_beta)
        self._tip = (OneEuroFilter(c.hand_min_cutoff, c.hand_beta),
                     OneEuroFilter(c.hand_min_cutoff, c.hand_beta))
        self._palm = (OneEuroFilter(c.hand_min_cutoff, c.hand_beta),
                      OneEuroFilter(c.hand_min_cutoff, c.hand_beta))
        self._pinch_f = OneEuroFilter(c.scalar_min_cutoff, 0.0)
        self._open_f = OneEuroFilter(c.scalar_min_cutoff, 0.0)
        self._pinch_h = Hysteresis(c.pinch_enter, c.pinch_exit)
        self._grab_h = Hysteresis(1.0 - c.grab_enter, 1.0 - c.grab_exit)  # on fist-ness
        self._push_armed = False
        self._prev_open: tuple[float, float] | None = None
        self._scales: deque[tuple[float, float]] = deque()
        self.head_aim: tuple[float, float] | None = None
        self.hand_aim: tuple[float, float] | None = None
        self._last_grab_xy: tuple[float, float] | None = None
        self._dwell_anchor: tuple[float, float] | None = None
        self._dwell_since = 0.0
        self._dwell_fired = False

    @property
    def pinching(self) -> bool:
        return self._pinch_h.active

    @property
    def grabbing(self) -> bool:
        return self._grab_h.active

    # -- public -------------------------------------------------------------

    def update(self, sample: Mapping[str, Any], t_ms: float) -> list[GameAction]:
        out: list[GameAction] = []
        face = sample.get("face")
        self._head(face if isinstance(face, Mapping) else None, t_ms, out)
        hands = sample.get("hands")
        self._hand(self._pick_hand(hands), t_ms, out)
        return out

    def tick(self, t_ms: float) -> list[GameAction]:
        """Advance time when no sample arrived (drives tracking-loss detection)."""
        out: list[GameAction] = []
        for src, mon in (("head", self.head_track), ("hand", self.hand_track)):
            for st in mon.advance(t_ms):
                self._on_track(src, st, t_ms, out)
        return out

    def force_lost(self, t_ms: float) -> list[GameAction]:
        """Input device gone (camera unplugged): drive both sources to `lost` now."""
        return self.tick(t_ms + self.cfg.lose_ms)

    # -- head ---------------------------------------------------------------

    def _head(self, face: Mapping[str, Any] | None, t_ms: float, out: list[GameAction]) -> None:
        good = face is not None and float(face.get("conf", 0.0)) >= self.cfg.min_conf
        for st in self.head_track.observe(good, t_ms):
            self._on_track("head", st, t_ms, out)
        if not good or face is None:
            return
        t_s = t_ms / 1000.0
        yaw = self._yaw(math.degrees(float(face["yaw"])), t_s)
        pitch = self._pitch(math.degrees(float(face["pitch"])), t_s)
        if self.head_track.state != "ok":
            return  # keep filters warm, but aim stays frozen until re-acquired
        c = self.cfg
        x = map_axis(yaw - c.neutral_yaw_deg, c.dead_zone_deg, c.yaw_range_deg)
        y = map_axis(pitch - c.neutral_pitch_deg, c.dead_zone_deg, c.pitch_range_deg)
        if self.head_aim is None or max(abs(x - self.head_aim[0]), abs(y - self.head_aim[1])) > c.aim_epsilon:
            self.head_aim = (x, y)
            out.append({"kind": "aim", "x": x, "y": y, "source": "head", "conf": float(face["conf"])})
        self._dwell(x, y, t_ms, out)

    def _dwell(self, x: float, y: float, t_ms: float, out: list[GameAction]) -> None:
        c = self.cfg
        anchor = self._dwell_anchor
        if anchor is None or math.hypot(x - anchor[0], y - anchor[1]) > c.dwell_radius:
            self._dwell_anchor, self._dwell_since, self._dwell_fired = (x, y), t_ms, False
            return
        if self._dwell_fired or math.hypot(*anchor) < c.dwell_min_offset:
            return
        if t_ms - self._dwell_since >= c.dwell_ms and self._debounce.allow("dwell:head", t_ms):
            self._dwell_fired = True
            out.append({"kind": "select", "phase": "start", "source": "head"})
            out.append({"kind": "select", "phase": "end", "source": "head"})

    # -- hand ---------------------------------------------------------------

    def _pick_hand(self, hands: Any) -> Mapping[str, Any] | None:
        if not isinstance(hands, Sequence) or not hands:
            return None
        best = max((h for h in hands if isinstance(h, Mapping)), key=lambda h: float(h.get("conf", 0.0)),
                   default=None)
        return best

    def _hand(self, hand: Mapping[str, Any] | None, t_ms: float, out: list[GameAction]) -> None:
        c = self.cfg
        good = hand is not None and float(hand.get("conf", 0.0)) >= c.min_conf
        for st in self.hand_track.observe(good, t_ms):
            self._on_track("hand", st, t_ms, out)
        if not good or hand is None:
            return
        t_s = t_ms / 1000.0
        tx, ty = (f(float(v), t_s) for f, v in zip(self._tip, hand["tip"]))
        px, py = (f(float(v), t_s) for f, v in zip(self._palm, hand["palm"]))
        pinch = self._pinch_f(float(hand["pinch"]), t_s)
        openness = self._open_f(float(hand["openness"]), t_s)
        rate = 0.0
        if self._prev_open is not None and t_ms > self._prev_open[1]:
            rate = (openness - self._prev_open[0]) / ((t_ms - self._prev_open[1]) / 1000.0)
        self._prev_open = (openness, t_ms)
        growth = self._scale_growth(hand.get("scale"), t_ms)
        if self.hand_track.state != "ok":
            return
        ax, ay = _clamp(tx * 2 - 1), _clamp(1 - ty * 2)
        if self.hand_aim is None or max(abs(ax - self.hand_aim[0]), abs(ay - self.hand_aim[1])) > c.aim_epsilon:
            self.hand_aim = (ax, ay)
            out.append({"kind": "aim", "x": ax, "y": ay, "source": "hand", "conf": float(hand["conf"])})
        gx, gy = _clamp(px * 2 - 1), _clamp(1 - py * 2)
        self._grab(openness, gx, gy, t_ms, out)
        if not self.grabbing:
            self._pinch(pinch, t_ms, out)
        self._push(openness, rate, growth, t_ms, out)

    def _grab(self, openness: float, x: float, y: float, t_ms: float, out: list[GameAction]) -> None:
        h = self._grab_h
        want = h.wants(1.0 - openness) and (h.active or not self.pinching)
        if want != h.active and self._debounce.allow("grab", t_ms):
            h.active = want
            self._last_grab_xy = (x, y)
            phase = "start" if want else "end"
            out.append({"kind": "grab", "phase": phase, "x": x, "y": y, "z": 0.0, "source": "hand"})
        elif h.active and self._last_grab_xy is not None:
            lx, ly = self._last_grab_xy
            if max(abs(x - lx), abs(y - ly)) > self.cfg.aim_epsilon:
                self._last_grab_xy = (x, y)
                out.append({"kind": "grab", "phase": "move", "x": x, "y": y, "z": 0.0, "source": "hand"})

    def _pinch(self, pinch: float, t_ms: float, out: list[GameAction]) -> None:
        h = self._pinch_h
        want = h.wants(pinch)
        if want != h.active and self._debounce.allow("select:hand", t_ms):
            h.active = want
            out.append({"kind": "select", "phase": "start" if want else "end", "source": "hand"})

    def _scale_growth(self, scale: Any, t_ms: float) -> float | None:
        """Relative growth of apparent palm size over the push window; None if unknown."""
        if not isinstance(scale, (int, float)) or scale <= 0:
            self._scales.clear()
            return None
        self._scales.append((t_ms, float(scale)))
        while self._scales and t_ms - self._scales[0][0] > self.cfg.push_window_ms:
            self._scales.popleft()
        return float(scale) / min(s for _, s in self._scales) - 1.0

    def _push(self, openness: float, rate: float, growth: float | None, t_ms: float,
              out: list[GameAction]) -> None:
        """Open-palm thrust: openness rising fast AND palm growing (approach). Both required;
        without a `scale` field there is no depth cue, so no push is emitted."""
        c = self.cfg
        if openness < c.push_rearm:
            self._push_armed = True
            return
        if (self._push_armed and openness >= c.push_open and rate >= c.push_min_rate
                and growth is not None and growth >= c.push_min_growth
                and self._debounce.allow("push", t_ms)):
            self._push_armed = False
            strength = _clamp((rate - c.push_min_rate) / (c.push_full_rate - c.push_min_rate), 0.0, 1.0)
            out.append({"kind": "push", "strength": round(0.2 + 0.8 * strength, 4), "source": "hand"})

    # -- tracking transitions ----------------------------------------------

    def _on_track(self, source: str, state: TrackState, t_ms: float, out: list[GameAction]) -> None:
        out.append({"kind": "tracking", "state": state, "source": source})
        if state != "lost":
            return
        if source == "head":
            self._yaw.reset()
            self._pitch.reset()
            self._dwell_anchor = None
            return
        # release held inputs so nothing stays stuck while the hand is gone
        if self.pinching:
            self._pinch_h.active = False
            out.append({"kind": "select", "phase": "end", "source": "hand"})
        if self.grabbing:
            self._grab_h.active = False
            x, y = self._last_grab_xy or (0.0, 0.0)
            out.append({"kind": "grab", "phase": "end", "x": x, "y": y, "z": 0.0, "source": "hand"})
        for f in (*self._tip, *self._palm, self._pinch_f, self._open_f):
            f.reset()
        self._prev_open = None
        self._scales.clear()
        self._push_armed = False
