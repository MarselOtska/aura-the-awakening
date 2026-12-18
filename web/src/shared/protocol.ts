// Mirror of aura/shared/PROTOCOL.md (v1). Keep in sync; the markdown file is binding.

export type Source = 'head' | 'hand' | 'phone-motion' | 'phone-touch' | 'keyboard' | 'mouse' | 'touch'

export type GameAction =
  | { kind: 'aim'; x: number; y: number; source: Source; conf: number }
  | { kind: 'select'; phase: 'start' | 'end'; source: Source }
  | { kind: 'grab'; phase: 'start' | 'move' | 'end'; x: number; y: number; z: number; source: Source }
  | { kind: 'push'; strength: number; source: Source }
  | { kind: 'steer'; x: number; y: number; source: Source }
  | { kind: 'boost'; phase: 'start' | 'end'; source: Source }
  | { kind: 'confirm'; source: Source }
  | { kind: 'back'; source: Source }
  | { kind: 'pause'; source: Source }
  | { kind: 'tracking'; state: TrackingState; source: Source }

export type ActionKind = GameAction['kind']
export type TrackingState = 'ok' | 'degraded' | 'lost'
export type Role = 'desktop' | 'phone' | 'engine'

export const PROTOCOL_VERSION = 1 as const

export interface FacePose {
  yaw: number // radians, + = player turns to their right (mirrored selfie view)
  pitch: number // radians, + = player looks up
  roll: number
  nose: [number, number]
  conf: number
}

export interface HandSummary {
  side: 'L' | 'R'
  pinch: number
  openness: number
  tip: [number, number]
  palm: [number, number]
  conf: number
}

export interface LandmarksMsg {
  v: 1
  type: 'landmarks'
  seq: number
  t: number
  srvT?: number
  face?: FacePose
  hands?: HandSummary[]
}

export interface MotionMsg {
  v: 1
  type: 'motion'
  seq: number
  t: number
  srvT?: number
  orient: { alpha: number; beta: number; gamma: number }
  accel?: { x: number; y: number; z: number }
}

export type TouchKind = 'tap' | 'hold-start' | 'hold-end' | 'swipe'
export type SwipeDir = 'up' | 'down' | 'left' | 'right'

export interface TouchMsg {
  v: 1
  type: 'touch'
  seq: number
  t: number
  srvT?: number
  action: TouchKind
  dir?: SwipeDir
  pad?: [number, number]
}

export interface RtcMsg {
  v: 1
  type: 'rtc'
  kind: 'offer' | 'answer' | 'ice'
  data: unknown
}

export interface HelloMsg {
  v: 1
  type: 'hello'
  role: Role
  token: string
  client: { ua: string; caps: string[] }
}

export interface WelcomeMsg {
  v: 1
  type: 'welcome'
  sid: string
  role: Role
  peers: Role[]
  expiresAt: number
  token?: string
}

export interface PeerMsg {
  v: 1
  type: 'peer'
  role: Role
  state: 'joined' | 'left'
}

export interface PingMsg { v: 1; type: 'ping' | 'pong'; t: number }
export interface ByeMsg { v: 1; type: 'bye' }
export interface StatsMsg {
  v: 1
  type: 'stats'
  fps: number
  inferMs: { p50: number; p95: number }
  dropped: number
  queue: number
}

export type WireMsg =
  | HelloMsg
  | WelcomeMsg
  | PeerMsg
  | LandmarksMsg
  | MotionMsg
  | TouchMsg
  | RtcMsg
  | PingMsg
  | ByeMsg
  | StatsMsg

export interface SessionInfo {
  sessionId: string
  desktopToken: string
  pairUrl: string
  qrSvg: string
  expiresAt: number // epoch seconds
}

export const CLOSE = {
  BAD_TOKEN: 4401,
  ROLE_TAKEN: 4403,
  EXPIRED: 4408,
  REVOKED: 4410,
} as const

/** Parse an incoming frame. Unknown or malformed frames return null (never fatal). */
export function parseWire(raw: unknown): WireMsg | null {
  if (typeof raw !== 'string') return null
  try {
    const m = JSON.parse(raw) as { type?: unknown }
    if (!m || typeof m !== 'object' || typeof m.type !== 'string') return null
    const known = ['hello', 'welcome', 'peer', 'landmarks', 'motion', 'touch', 'rtc', 'ping', 'pong', 'bye', 'stats']
    return known.includes(m.type) ? (m as WireMsg) : null
  } catch {
    return null
  }
}
