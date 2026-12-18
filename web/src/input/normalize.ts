// Pure normalization from every raw source to GameAction. Stateful classes keep per-source filters;
// all of them take `now` (ms) explicitly so they are deterministic under test.
import type { FacePose, GameAction, HandSummary, MotionMsg, Source, TouchMsg } from '../shared/protocol'
import { OneEuro2 } from './oneEuro'
import { PinchDetector, PushDetector, TrackingMonitor } from './gestures'
import { bindingForCode } from './bindings'

export const clamp = (v: number, lo = -1, hi = 1) => Math.min(hi, Math.max(lo, v))

/** Minimum confidence for a body sample to drive aim at all. */
export const MIN_AIM_CONF = 0.5

export interface HeadCalibration {
  yaw0: number
  pitch0: number
  yawRange: number // radians mapped to full deflection
  pitchRange: number
}

export const DEFAULT_HEAD_CAL: HeadCalibration = { yaw0: 0, pitch0: 0, yawRange: 0.32, pitchRange: 0.22 }

export function faceToAim(face: Pick<FacePose, 'yaw' | 'pitch'>, cal: HeadCalibration = DEFAULT_HEAD_CAL): [number, number] {
  return [clamp((face.yaw - cal.yaw0) / cal.yawRange), clamp((face.pitch - cal.pitch0) / cal.pitchRange)]
}

/** Normalized camera coordinates ([0,1], y down, already mirrored) to aim space ([-1,1], y up). */
export function frameToAim(p: [number, number]): [number, number] {
  return [clamp(p[0] * 2 - 1), clamp(1 - p[1] * 2)]
}

export class HeadNormalizer {
  cal: HeadCalibration = { ...DEFAULT_HEAD_CAL }
  private filt = new OneEuro2(0.9, 0.03)
  readonly tracking = new TrackingMonitor()
  last: FacePose | null = null
  constructor(public source: Source = 'head') {}

  update(face: FacePose | undefined, now: number): GameAction[] {
    const out: GameAction[] = []
    if (face) {
      this.last = face
      const t = this.tracking.sample(face.conf, now)
      if (t) out.push({ kind: 'tracking', state: t, source: this.source })
      if (face.conf >= MIN_AIM_CONF) {
        const [rx, ry] = faceToAim(face, this.cal)
        const [x, y] = this.filt.filter(rx, ry, now)
        out.push({ kind: 'aim', x, y, source: this.source, conf: face.conf })
      }
    } else {
      const t = this.tracking.tick(now)
      if (t) out.push({ kind: 'tracking', state: t, source: this.source })
    }
    return out
  }

  /** Make the current raw pose the neutral center. */
  calibrateCenter(face: Pick<FacePose, 'yaw' | 'pitch'> | null = this.last): void {
    if (!face) return
    this.cal = { ...this.cal, yaw0: face.yaw, pitch0: face.pitch }
    this.filt.reset()
  }

  /** Widen/narrow the range from the extreme poses the player reached comfortably. */
  calibrateRange(maxYaw: number, maxPitch: number): void {
    this.cal = {
      ...this.cal,
      yawRange: clamp(maxYaw * 0.85, 0.12, 0.6),
      pitchRange: clamp(maxPitch * 0.85, 0.08, 0.45),
    }
  }
}

/** Pick the hand that drives the cursor: highest confidence, ties go to the right hand. */
export function primaryHand(hands: HandSummary[] | undefined): HandSummary | undefined {
  if (!hands || hands.length === 0) return undefined
  return [...hands].sort((a, b) => b.conf - a.conf || (a.side === 'R' ? -1 : 1))[0]
}

export class HandNormalizer {
  private filt = new OneEuro2(1.2, 0.05)
  readonly pinch = new PinchDetector()
  readonly pushDet = new PushDetector()
  readonly tracking = new TrackingMonitor()
  aim: [number, number] = [0, 0]
  constructor(public source: Source = 'hand') {}

  update(hands: HandSummary[] | undefined, now: number): GameAction[] {
    const out: GameAction[] = []
    const h = primaryHand(hands)
    const src = this.source
    if (!h) {
      const t = this.tracking.tick(now)
      if (t) out.push({ kind: 'tracking', state: t, source: src })
      if (this.tracking.state === 'lost') this.releaseInto(out)
      return out
    }
    const t = this.tracking.sample(h.conf, now)
    if (t) out.push({ kind: 'tracking', state: t, source: src })
    if (h.conf < MIN_AIM_CONF) {
      if (this.tracking.state === 'lost') this.releaseInto(out)
      return out
    }
    const [rx, ry] = frameToAim(h.palm)
    const [x, y] = this.filt.filter(rx, ry, now)
    this.aim = [x, y]
    out.push({ kind: 'aim', x, y, source: src, conf: h.conf })
    out.push({ kind: 'steer', x, y, source: src })

    const edge = this.pinch.update(h.pinch, now)
    if (edge === 'start') {
      out.push({ kind: 'select', phase: 'start', source: src })
      out.push({ kind: 'grab', phase: 'start', x, y, z: 0, source: src })
    } else if (edge === 'end') {
      out.push({ kind: 'select', phase: 'end', source: src })
      out.push({ kind: 'grab', phase: 'end', x, y, z: 0, source: src })
    } else if (this.pinch.pinched) {
      out.push({ kind: 'grab', phase: 'move', x, y, z: 0, source: src })
    }
    if (!this.pinch.pinched) {
      const s = this.pushDet.update(h.openness, now)
      if (s !== null) out.push({ kind: 'push', strength: s, source: src })
    }
    return out
  }

  private releaseInto(out: GameAction[]): void {
    if (this.pinch.release()) {
      const [x, y] = this.aim
      out.push({ kind: 'select', phase: 'end', source: this.source })
      out.push({ kind: 'grab', phase: 'end', x, y, z: 0, source: this.source })
    }
  }
}

/**
 * Phone held in portrait, screen facing the player.
 * gamma (left/right tilt, +-30 deg) -> x; beta relative to neutral (+-25 deg) -> y (tilt top away = up).
 */
export class MotionNormalizer {
  beta0: number | null = null
  gamma0 = 0
  private filt = new OneEuro2(1.5, 0.05)
  constructor(
    public gammaRange = 30,
    public betaRange = 25,
  ) {}

  recenter(): void {
    this.beta0 = null
  }

  update(m: Pick<MotionMsg, 'orient'>, now: number): GameAction[] {
    const { beta, gamma } = m.orient
    if (this.beta0 === null) {
      this.beta0 = beta
      this.gamma0 = gamma
    }
    const rx = clamp((gamma - this.gamma0) / this.gammaRange)
    const ry = clamp(-(beta - this.beta0) / this.betaRange)
    const [x, y] = this.filt.filter(rx, ry, now)
    return [
      { kind: 'steer', x, y, source: 'phone-motion' },
      { kind: 'aim', x, y, source: 'phone-motion', conf: 1 },
    ]
  }
}

/** Phone touch pad gestures. Tap = select pulse + confirm; hold = grab; swipe up = push; swipe left = back. */
export function touchToActions(m: Pick<TouchMsg, 'action' | 'dir' | 'pad'>): GameAction[] {
  const src: Source = 'phone-touch'
  const out: GameAction[] = []
  const [x, y] = m.pad ? frameToAim(m.pad) : [0, 0]
  if (m.pad) out.push({ kind: 'aim', x, y, source: src, conf: 1 })
  switch (m.action) {
    case 'tap':
      out.push({ kind: 'select', phase: 'start', source: src })
      out.push({ kind: 'select', phase: 'end', source: src })
      out.push({ kind: 'confirm', source: src })
      break
    case 'hold-start':
      out.push({ kind: 'select', phase: 'start', source: src })
      out.push({ kind: 'grab', phase: 'start', x, y, z: 0, source: src })
      out.push({ kind: 'boost', phase: 'start', source: src })
      break
    case 'hold-end':
      out.push({ kind: 'select', phase: 'end', source: src })
      out.push({ kind: 'grab', phase: 'end', x, y, z: 0, source: src })
      out.push({ kind: 'boost', phase: 'end', source: src })
      break
    case 'swipe':
      if (m.dir === 'up') out.push({ kind: 'push', strength: 1, source: src })
      else if (m.dir === 'left') out.push({ kind: 'back', source: src })
      else if (m.dir === 'down') out.push({ kind: 'pause', source: src })
      break
  }
  return out
}

/** Discrete keyboard actions (aim keys are continuous and handled by KeyboardAim). */
export function keyToActions(code: string, down: boolean, repeat: boolean): GameAction[] {
  const b = bindingForCode(code)
  if (!b || repeat) return []
  const src: Source = 'keyboard'
  switch (b.id) {
    case 'select':
      return [
        { kind: 'select', phase: down ? 'start' : 'end', source: src },
        { kind: 'grab', phase: down ? 'start' : 'end', x: 0, y: 0, z: 0, source: src },
      ]
    case 'push':
      return down ? [{ kind: 'push', strength: 1, source: src }] : []
    case 'boost':
      return [{ kind: 'boost', phase: down ? 'start' : 'end', source: src }]
    case 'confirm':
      return down ? [{ kind: 'confirm', source: src }] : []
    case 'back':
      return down ? [{ kind: 'back', source: src }] : []
    case 'pause':
      return down ? [{ kind: 'pause', source: src }] : []
    default:
      return []
  }
}

/** Keyboard cursor: held arrows move a virtual cursor; steer is the held direction itself. */
export class KeyboardAim {
  x = 0
  y = 0
  private held = new Set<string>()
  constructor(public speed = 1.25) {}

  setKey(code: string, down: boolean): boolean {
    const b = bindingForCode(code)
    if (!b || !b.id.startsWith('aim-')) return false
    if (down) this.held.add(b.id)
    else this.held.delete(b.id)
    return true
  }

  direction(): [number, number] {
    const dx = (this.held.has('aim-right') ? 1 : 0) - (this.held.has('aim-left') ? 1 : 0)
    const dy = (this.held.has('aim-up') ? 1 : 0) - (this.held.has('aim-down') ? 1 : 0)
    return [dx, dy]
  }

  get active(): boolean {
    return this.held.size > 0
  }

  /** Advance dt seconds. Returns actions only when something is held or just released. */
  tick(dt: number, wasActive: boolean): GameAction[] {
    const [dx, dy] = this.direction()
    if (!this.active && !wasActive) return []
    this.x = clamp(this.x + dx * this.speed * dt)
    this.y = clamp(this.y + dy * this.speed * dt)
    return [
      { kind: 'aim', x: this.x, y: this.y, source: 'keyboard', conf: 1 },
      { kind: 'steer', x: dx, y: dy, source: 'keyboard' },
    ]
  }

  setPosition(x: number, y: number): void {
    this.x = clamp(x)
    this.y = clamp(y)
  }
}

/** Pointer (mouse or touch) position in an element to aim space. */
export function pointerToAim(clientX: number, clientY: number, rect: { left: number; top: number; width: number; height: number }): [number, number] {
  const nx = (clientX - rect.left) / Math.max(1, rect.width)
  const ny = (clientY - rect.top) / Math.max(1, rect.height)
  return frameToAim([nx, ny])
}
