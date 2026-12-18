// Session client shared by the desktop game and the phone companion.
// REST: create / revoke sessions. Socket: hello handshake, relay, ping quality, reconnect with backoff,
// immediate disconnect, expiry. Everything time- and socket-related is injectable for tests.
import { CLOSE, PROTOCOL_VERSION, parseWire, type Role, type SessionInfo, type WireMsg } from '../shared/protocol'
import { QualityMeter, backoffDelay, type Quality } from './quality'

export type SocketStatus =
  | 'idle'
  | 'connecting'
  | 'open' // hello acknowledged (welcome received)
  | 'reconnecting'
  | 'closed' // closed by us
  | 'expired'
  | 'revoked'
  | 'rejected' // bad token / role taken

export interface WsLike {
  readyState: number
  send(data: string): void
  close(code?: number, reason?: string): void
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onclose: ((ev: { code: number; reason?: string }) => void) | null
  onerror: ((ev: unknown) => void) | null
}

export type WsFactory = (url: string) => WsLike

export interface Clock {
  now(): number
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(id: unknown): void
  setInterval(fn: () => void, ms: number): unknown
  clearInterval(id: unknown): void
}

export const realClock: Clock = {
  now: () => Date.now(),
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
  setInterval: (fn, ms) => setInterval(fn, ms),
  clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
}

export interface SocketOptions {
  url: string
  role: Role
  token: string
  caps?: string[]
  ws?: WsFactory
  clock?: Clock
  maxAttempts?: number
  rand?: () => number
  /** epoch seconds; the socket reports 'expired' when reached */
  expiresAt?: number
}

type Listener<T> = (v: T) => void

export const API_BASE = '/api'

/** Build the WS URL for a session on the current origin (works behind the Vite proxy and on :8443). */
export function wsUrl(sid: string, origin: { protocol: string; host: string } = location): string {
  const proto = origin.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${origin.host}/ws/${encodeURIComponent(sid)}`
}

export async function createSession(fetchImpl: typeof fetch = fetch): Promise<SessionInfo> {
  const res = await fetchImpl(`${API_BASE}/sessions`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' })
  if (res.status !== 201 && !res.ok) throw new Error(`session create failed: HTTP ${res.status}`)
  const j = (await res.json()) as SessionInfo
  if (!j.sessionId || !j.desktopToken) throw new Error('session create: malformed response')
  return j
}

export async function revokeSession(sid: string, token: string, fetchImpl: typeof fetch = fetch): Promise<void> {
  try {
    await fetchImpl(`${API_BASE}/sessions/${encodeURIComponent(sid)}`, {
      method: 'DELETE',
      headers: { authorization: `Bearer ${token}` },
      keepalive: true,
    })
  } catch {
    /* best effort: the socket is closed regardless */
  }
}

export async function engineHealth(fetchImpl: typeof fetch = fetch): Promise<boolean> {
  try {
    const ctl = new AbortController()
    const t = setTimeout(() => ctl.abort(), 2500)
    const res = await fetchImpl(`${API_BASE}/health`, { signal: ctl.signal })
    clearTimeout(t)
    if (!res.ok) return false
    const j = (await res.json()) as { ok?: boolean }
    return !!j.ok
  } catch {
    return false
  }
}

/** Parse `#s=..&t=..` from a pairing URL fragment. */
export function parsePairFragment(hash: string): { sid: string; token: string } | null {
  const p = new URLSearchParams(hash.replace(/^#/, ''))
  const sid = p.get('s')
  const token = p.get('t')
  return sid && token ? { sid, token } : null
}

export class SessionSocket {
  status: SocketStatus = 'idle'
  readonly quality = new QualityMeter()
  peers: Role[] = []
  attempt = 0
  expiresAt: number | undefined
  private ws: WsLike | null = null
  private clock: Clock
  private factory: WsFactory
  private pingTimer: unknown = null
  private retryTimer: unknown = null
  private expiryTimer: unknown = null
  private token: string
  private statusL = new Set<Listener<SocketStatus>>()
  private msgL = new Set<Listener<WireMsg>>()

  constructor(private opts: SocketOptions) {
    this.clock = opts.clock ?? realClock
    this.factory = opts.ws ?? ((u) => new WebSocket(u) as unknown as WsLike)
    this.token = opts.token
    this.expiresAt = opts.expiresAt
  }

  onStatus(fn: Listener<SocketStatus>): () => void {
    this.statusL.add(fn)
    return () => this.statusL.delete(fn)
  }
  onMessage(fn: Listener<WireMsg>): () => void {
    this.msgL.add(fn)
    return () => this.msgL.delete(fn)
  }

  private setStatus(s: SocketStatus): void {
    if (this.status === s) return
    this.status = s
    for (const fn of [...this.statusL]) fn(s)
  }

  get terminal(): boolean {
    return this.status === 'closed' || this.status === 'expired' || this.status === 'revoked' || this.status === 'rejected'
  }

  connect(): void {
    if (this.terminal) return
    this.setStatus(this.attempt === 0 ? 'connecting' : 'reconnecting')
    this.armExpiry()
    let ws: WsLike
    try {
      ws = this.factory(this.opts.url)
    } catch {
      this.scheduleRetry()
      return
    }
    this.ws = ws
    ws.onopen = () => {
      this.sendRaw({
        v: PROTOCOL_VERSION,
        type: 'hello',
        role: this.opts.role,
        token: this.token,
        client: { ua: typeof navigator !== 'undefined' ? navigator.userAgent : 'test', caps: this.opts.caps ?? [] },
      })
    }
    ws.onmessage = (ev) => this.handle(ev.data)
    ws.onerror = () => {
      /* onclose follows */
    }
    ws.onclose = (ev) => this.handleClose(ev.code)
  }

  private handle(raw: unknown): void {
    const m = parseWire(raw)
    if (!m) return
    const now = this.clock.now()
    if (m.type === 'welcome') {
      this.attempt = 0
      this.peers = m.peers
      if (m.expiresAt) this.expiresAt = m.expiresAt
      if (m.token) this.token = m.token // resume token, if the server issues one
      this.armExpiry()
      this.setStatus('open')
      this.startPing()
    } else if (m.type === 'peer') {
      this.peers = m.state === 'joined' ? [...new Set([...this.peers, m.role])] : this.peers.filter((r) => r !== m.role)
    } else if (m.type === 'pong') {
      this.quality.addSample(Math.max(0, now - m.t), now)
    } else if (m.type === 'ping') {
      this.sendRaw({ v: 1, type: 'pong', t: m.t })
    } else if (m.type === 'bye') {
      this.teardown()
      this.setStatus('revoked')
    }
    for (const fn of [...this.msgL]) fn(m)
  }

  private handleClose(code: number): void {
    this.stopPing()
    this.ws = null
    if (this.terminal) return
    if (code === CLOSE.REVOKED) return this.setStatus('revoked')
    if (code === CLOSE.EXPIRED) return this.setStatus('expired')
    if (code === CLOSE.BAD_TOKEN || code === CLOSE.ROLE_TAKEN) return this.setStatus('rejected')
    this.scheduleRetry()
  }

  private scheduleRetry(): void {
    const max = this.opts.maxAttempts ?? 12
    if (this.attempt >= max) {
      this.setStatus('closed')
      return
    }
    const delay = backoffDelay(this.attempt, 500, 8000, this.opts.rand)
    this.attempt++
    this.setStatus('reconnecting')
    this.retryTimer = this.clock.setTimeout(() => {
      this.retryTimer = null
      this.connect()
    }, delay)
  }

  private startPing(): void {
    this.stopPing()
    const ping = () => this.sendRaw({ v: 1, type: 'ping', t: this.clock.now() })
    ping()
    this.pingTimer = this.clock.setInterval(ping, 1000)
  }
  private stopPing(): void {
    if (this.pingTimer !== null) this.clock.clearInterval(this.pingTimer)
    this.pingTimer = null
  }

  private armExpiry(): void {
    if (this.expiryTimer !== null) this.clock.clearTimeout(this.expiryTimer)
    this.expiryTimer = null
    if (!this.expiresAt) return
    const ms = this.expiresAt * 1000 - this.clock.now()
    if (ms <= 0) {
      this.teardown()
      this.setStatus('expired')
      return
    }
    this.expiryTimer = this.clock.setTimeout(() => {
      this.teardown()
      this.setStatus('expired')
    }, Math.min(ms, 2 ** 31 - 1))
  }

  private sendRaw(m: object): boolean {
    if (!this.ws || this.ws.readyState !== 1) return false
    try {
      this.ws.send(JSON.stringify(m))
      return true
    } catch {
      return false
    }
  }

  /** Send a protocol message (adds v:1). Dropped silently when not open. */
  send(m: { type: string; [k: string]: unknown }): boolean {
    if (this.status !== 'open') return false
    return this.sendRaw({ v: 1, ...m })
  }

  private teardown(): void {
    this.stopPing()
    if (this.retryTimer !== null) this.clock.clearTimeout(this.retryTimer)
    if (this.expiryTimer !== null) this.clock.clearTimeout(this.expiryTimer)
    this.retryTimer = null
    this.expiryTimer = null
    const ws = this.ws
    this.ws = null
    if (ws) {
      ws.onclose = null
      ws.onmessage = null
      try {
        ws.close(1000, 'bye')
      } catch {
        /* ignore */
      }
    }
  }

  /** Immediate disconnect. `bye` tells the server to revoke the session (phone Disconnect button). */
  disconnect(sendBye = false): void {
    if (sendBye) this.sendRaw({ v: 1, type: 'bye' })
    this.teardown()
    this.setStatus('closed')
  }

  qualityNow(): Quality {
    return this.quality.grade(this.clock.now())
  }
}
