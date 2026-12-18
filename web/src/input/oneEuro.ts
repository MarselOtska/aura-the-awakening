// One Euro filter (Casiez, Roussel, Vogel 2012): low jitter at rest, low lag in motion.

function alpha(cutoff: number, dt: number): number {
  const tau = 1 / (2 * Math.PI * cutoff)
  return 1 / (1 + tau / dt)
}

export class OneEuro {
  private xPrev: number | null = null
  private dxPrev = 0
  private tPrev = 0

  constructor(
    public minCutoff = 1.0,
    public beta = 0.02,
    public dCutoff = 1.0,
  ) {}

  /** t in milliseconds. */
  filter(x: number, t: number): number {
    if (this.xPrev === null) {
      this.xPrev = x
      this.tPrev = t
      return x
    }
    const dt = Math.max((t - this.tPrev) / 1000, 1e-3)
    this.tPrev = t
    const dx = (x - this.xPrev) / dt
    const aD = alpha(this.dCutoff, dt)
    const dxHat = aD * dx + (1 - aD) * this.dxPrev
    const cutoff = this.minCutoff + this.beta * Math.abs(dxHat)
    const a = alpha(cutoff, dt)
    const xHat = a * x + (1 - a) * this.xPrev
    this.xPrev = xHat
    this.dxPrev = dxHat
    return xHat
  }

  reset(): void {
    this.xPrev = null
    this.dxPrev = 0
  }
}

export class OneEuro2 {
  readonly fx: OneEuro
  readonly fy: OneEuro
  constructor(minCutoff = 1.0, beta = 0.02) {
    this.fx = new OneEuro(minCutoff, beta)
    this.fy = new OneEuro(minCutoff, beta)
  }
  filter(x: number, y: number, t: number): [number, number] {
    return [this.fx.filter(x, t), this.fy.filter(y, t)]
  }
  reset(): void {
    this.fx.reset()
    this.fy.reset()
  }
}
