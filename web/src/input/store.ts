// Aggregated live input state. Written by the router (outside React), read in useFrame via getState().
import { createStore } from 'zustand/vanilla'
import { useStore } from 'zustand'
import type { GameAction, Source, TrackingState } from '../shared/protocol'
import { actions } from './bus'

export type InputMode = 'phone' | 'webcam' | 'keys'

export interface InputState {
  aim: { x: number; y: number; source: Source; conf: number; t: number }
  steer: { x: number; y: number; source: Source; t: number }
  selecting: boolean
  grabbing: boolean
  boosting: boolean
  tracking: TrackingState
  trackingSource: Source
  lastSource: Source
  lastSourceAt: number
}

export const input = createStore<InputState>(() => ({
  aim: { x: 0, y: 0, source: 'keyboard', conf: 1, t: 0 },
  steer: { x: 0, y: 0, source: 'keyboard', t: 0 },
  selecting: false,
  grabbing: false,
  boosting: false,
  tracking: 'ok',
  trackingSource: 'keyboard',
  lastSource: 'keyboard',
  lastSourceAt: 0,
}))

export const useInput = <T,>(sel: (s: InputState) => T) => useStore(input, sel)

/** Body sources yield to explicit keyboard/mouse use for this long, so players can mix freely. */
export const MANUAL_PRIORITY_MS = 1200
const manual = (s: Source) => s === 'keyboard' || s === 'mouse' || s === 'touch'

/** Pure reducer: applies one action to state. Exported for tests. */
export function reduceInput(s: InputState, a: GameAction, now: number): Partial<InputState> | null {
  const bodyBlocked = !manual(a.source) && manual(s.lastSource) && now - s.lastSourceAt < MANUAL_PRIORITY_MS
  switch (a.kind) {
    case 'aim':
      if (bodyBlocked) return null
      return { aim: { x: a.x, y: a.y, source: a.source, conf: a.conf, t: now }, lastSource: a.source, lastSourceAt: now }
    case 'steer':
      if (bodyBlocked) return null
      return { steer: { x: a.x, y: a.y, source: a.source, t: now } }
    case 'select':
      return { selecting: a.phase === 'start', lastSource: a.source, lastSourceAt: now }
    case 'grab':
      if (a.phase === 'move') return null
      return { grabbing: a.phase === 'start' }
    case 'boost':
      return { boosting: a.phase === 'start' }
    case 'tracking':
      return { tracking: a.state, trackingSource: a.source }
    default:
      return null
  }
}

let wired = false
export function wireInputStore(): void {
  if (wired) return
  wired = true
  actions.on((a) => {
    const patch = reduceInput(input.getState(), a, performance.now())
    if (patch) input.setState(patch)
  })
}

export function sourceLabel(s: Source): string {
  switch (s) {
    case 'head':
      return 'HEAD'
    case 'hand':
      return 'HAND'
    case 'phone-motion':
    case 'phone-touch':
      return 'PHONE'
    case 'mouse':
      return 'MOUSE'
    case 'touch':
      return 'TOUCH'
    default:
      return 'KEYS'
  }
}
