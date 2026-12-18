// Accessibility parameters as pure functions so they can be tested and shared.

export interface AssistParams {
  targetScale: number // hit target multiplier
  timerScale: number // multiplies the speed of anything time-pressured
  autoAim: boolean
  autoAimRadius: number // in aim space units
}

export function assistParams(assist: boolean): AssistParams {
  return assist
    ? { targetScale: 1.6, timerScale: 0.5, autoAim: true, autoAimRadius: 0.35 }
    : { targetScale: 1, timerScale: 1, autoAim: false, autoAimRadius: 0 }
}

export interface MotionPrefs {
  cameraCuts: boolean
  grain: boolean
  particleScale: number
  flicker: boolean
}

export function motionPrefs(reduced: boolean): MotionPrefs {
  return reduced
    ? { cameraCuts: true, grain: false, particleScale: 0.25, flicker: false }
    : { cameraCuts: false, grain: true, particleScale: 1, flicker: true }
}

export interface AimTarget {
  id: string
  x: number
  y: number
  r: number // hit radius in aim space
}

/** Which target (if any) the aim point is over, after assist scaling. Nearest wins. */
export function hitTest(x: number, y: number, targets: readonly AimTarget[], scale = 1): AimTarget | null {
  let best: AimTarget | null = null
  let bestD = Infinity
  for (const t of targets) {
    const d = Math.hypot(x - t.x, y - t.y)
    if (d <= t.r * scale && d < bestD) {
      best = t
      bestD = d
    }
  }
  return best
}

/** Auto-aim: pull the aim point toward the nearest target within radius (assist only). */
export function autoAim(x: number, y: number, targets: readonly AimTarget[], radius: number, pull = 0.55): [number, number] {
  if (radius <= 0) return [x, y]
  let best: AimTarget | null = null
  let bestD = Infinity
  for (const t of targets) {
    const d = Math.hypot(x - t.x, y - t.y)
    if (d < radius && d < bestD) {
      best = t
      bestD = d
    }
  }
  if (!best) return [x, y]
  const k = pull * (1 - bestD / radius)
  return [x + (best.x - x) * k, y + (best.y - y) * k]
}

export function prefersReducedMotion(): boolean {
  try {
    return typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}
