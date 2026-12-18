// Remote adapter: phone (or engine) wire messages -> GameAction, through the same normalizers as local input.
import type { LandmarksMsg, MotionMsg, TouchMsg, WireMsg } from '../shared/protocol'
import { actions } from './bus'
import { HandNormalizer, HeadNormalizer, MotionNormalizer, touchToActions } from './normalize'

export class RemoteInput {
  readonly head = new HeadNormalizer('head')
  readonly hand = new HandNormalizer('hand')
  readonly motion = new MotionNormalizer()
  private lastSeq = { landmarks: -1, motion: -1, touch: -1 }
  constructor(private emit = actions.emit) {}

  /** Returns true if the message was consumed. Out-of-order frames (seq <= last) are dropped. */
  handle(m: WireMsg, now = performance.now()): boolean {
    switch (m.type) {
      case 'landmarks':
        return this.onLandmarks(m, now)
      case 'motion':
        return this.onMotion(m, now)
      case 'touch':
        return this.onTouch(m)
      default:
        return false
    }
  }

  /** Call ~10 Hz so tracking degrades to lost even when no frames arrive. */
  tick(now = performance.now()): void {
    for (const a of this.head.update(undefined, now)) this.emit(a)
    for (const a of this.hand.update(undefined, now)) this.emit(a)
  }

  private fresh(kind: keyof RemoteInput['lastSeq'], seq: number): boolean {
    // a seq lower than the last by a lot means the phone restarted; accept and resync
    if (seq <= this.lastSeq[kind] && this.lastSeq[kind] - seq < 1000) return false
    this.lastSeq[kind] = seq
    return true
  }

  private onLandmarks(m: LandmarksMsg, now: number): boolean {
    if (!this.fresh('landmarks', m.seq)) return false
    for (const a of this.head.update(m.face, now)) this.emit(a)
    for (const a of this.hand.update(m.hands, now)) this.emit(a)
    return true
  }
  private onMotion(m: MotionMsg, now: number): boolean {
    if (!this.fresh('motion', m.seq)) return false
    for (const a of this.motion.update(m, now)) this.emit(a)
    return true
  }
  private onTouch(m: TouchMsg): boolean {
    if (!this.fresh('touch', m.seq)) return false
    for (const a of touchToActions(m)) this.emit(a)
    return true
  }
}
