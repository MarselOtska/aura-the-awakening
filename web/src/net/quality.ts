// Connection quality from ping RTT and jitter (RFC 3550-style smoothed jitter).

export type Quality = 'good' | 'fair' | 'poor' | 'offline'

export class QualityMeter {
  rtt = 0
  jitter = 0
  samples = 0
  lastPongAt = -Infinity
  private prevRtt: number | null = null

  addSample(rtt: number, now: number): void {
    this.lastPongAt = now
    this.samples++
    this.rtt = this.samples === 1 ? rtt : this.rtt * 0.8 + rtt * 0.2
    if (this.prevRtt !== null) this.jitter += (Math.abs(rtt - this.prevRtt) - this.jitter) / 16
    this.prevRtt = rtt
  }

  grade(now: number): Quality {
    if (this.samples === 0 || now - this.lastPongAt > 3500) return 'offline'
    if (this.rtt < 80 && this.jitter < 20) return 'good'
    if (this.rtt < 220 && this.jitter < 60) return 'fair'
    return 'poor'
  }

  /** 0..3 segments for the HUD meter. */
  bars(now: number): number {
    return { good: 3, fair: 2, poor: 1, offline: 0 }[this.grade(now)]
  }

  reset(): void {
    this.rtt = 0
    this.jitter = 0
    this.samples = 0
    this.prevRtt = null
    this.lastPongAt = -Infinity
  }
}

/** Exponential backoff with full jitter, capped. attempt starts at 0. */
export function backoffDelay(attempt: number, base = 500, cap = 8000, rand: () => number = Math.random): number {
  const exp = Math.min(cap, base * 2 ** attempt)
  return Math.round(exp / 2 + rand() * (exp / 2))
}
