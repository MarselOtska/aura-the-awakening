// Pure gesture primitives. No DOM, no timers: every method takes `now` in ms so tests are deterministic.
import type { TrackingState } from '../shared/protocol'

export const PINCH_ON = 0.75
export const PINCH_OFF = 0.55
export const DEBOUNCE_MS = 150
export const DWELL_MS = 800

/** Debounce: accept a state change only if DEBOUNCE_MS passed since the last accepted change. */
export class Debouncer {
  private last = -Infinity
  constructor(public ms = DEBOUNCE_MS) {}
  accept(now: number): boolean {
    if (now - this.last < this.ms) return false
    this.last = now
    return true
  }
  reset(): void {
    this.last = -Infinity
  }
}

export type PinchEdge = 'start' | 'end' | null

/** Pinch with hysteresis (on >= 0.75, off <= 0.55) and 150 ms debounce. */
export class PinchDetector {
  pinched = false
  private db: Debouncer
  constructor(
    public on = PINCH_ON,
    public off = PINCH_OFF,
    debounceMs = DEBOUNCE_MS,
  ) {
    this.db = new Debouncer(debounceMs)
  }
  update(value: number, now: number): PinchEdge {
    if (!this.pinched && value >= this.on && this.db.accept(now)) {
      this.pinched = true
      return 'start'
    }
    if (this.pinched && value <= this.off && this.db.accept(now)) {
      this.pinched = false
      return 'end'
    }
    return null
  }
  /** Force release (tracking lost while pinched). */
  release(): PinchEdge {
    if (!this.pinched) return null
    this.pinched = false
    return 'end'
  }
}

/**
 * Open-palm thrust: openness goes from a fist-ish (< 0.4) to open (> 0.85) within `windowMs`.
 * One push per thrust; requires closing again before the next.
 */
export class PushDetector {
  private closedAt = -Infinity
  private armed = false
  private db = new Debouncer(400)
  constructor(public windowMs = 450) {}
  update(openness: number, now: number): number | null {
    if (openness < 0.4) {
      this.closedAt = now
      this.armed = true
      return null
    }
    if (this.armed && openness > 0.85 && now - this.closedAt <= this.windowMs && this.db.accept(now)) {
      this.armed = false
      const speed = 1 - (now - this.closedAt) / this.windowMs
      return Math.min(1, Math.max(0.3, 0.3 + speed * 0.7))
    }
    return null
  }
}

/**
 * Dwell: hold the cursor on the same target for `ms`. Progress resets when the target changes.
 * `update` returns progress 0..1 and `done` exactly once per completed dwell.
 */
export class Dwell {
  private target: string | null = null
  private since = 0
  private fired = false
  progress = 0
  constructor(public ms = DWELL_MS) {}
  update(target: string | null, now: number): { target: string | null; progress: number; done: boolean } {
    if (target !== this.target) {
      this.target = target
      this.since = now
      this.fired = false
    }
    if (target === null) {
      this.progress = 0
      return { target, progress: 0, done: false }
    }
    this.progress = Math.min(1, (now - this.since) / this.ms)
    let done = false
    if (this.progress >= 1 && !this.fired) {
      this.fired = true
      done = true
    }
    return { target, progress: this.progress, done }
  }
  reset(): void {
    this.target = null
    this.progress = 0
    this.fired = false
  }
}

export interface TrackingThresholds {
  okConf: number
  lostConf: number
  staleMs: number
  lostMs: number
}

export const TRACKING: TrackingThresholds = { okConf: 0.6, lostConf: 0.3, staleMs: 250, lostMs: 800 }

/**
 * Tracking state machine: ok -> degraded -> lost and back.
 * - ok: fresh sample with conf >= okConf
 * - degraded: low conf, or no sample for staleMs
 * - lost: no usable sample (conf >= lostConf) for lostMs
 * `sample` records a measurement; `tick` advances time. Both return the new state when it changed, else null.
 */
export class TrackingMonitor {
  state: TrackingState = 'lost'
  private lastSample = -Infinity
  private lastUsable = -Infinity
  private lastConf = 0
  constructor(public th: TrackingThresholds = TRACKING) {}

  sample(conf: number, now: number): TrackingState | null {
    this.lastSample = now
    this.lastConf = conf
    if (conf >= this.th.lostConf) this.lastUsable = now
    return this.tick(now)
  }

  tick(now: number): TrackingState | null {
    const next = this.evaluate(now)
    if (next === this.state) return null
    this.state = next
    return next
  }

  private evaluate(now: number): TrackingState {
    if (now - this.lastUsable > this.th.lostMs) return 'lost'
    if (now - this.lastSample > this.th.staleMs) return 'degraded'
    if (this.lastConf >= this.th.okConf) return 'ok'
    return 'degraded'
  }
}
