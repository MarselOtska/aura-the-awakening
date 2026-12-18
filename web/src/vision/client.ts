// VisionClient: pulls frames from a <video> with requestVideoFrameCallback at its own cadence,
// ships them to the vision worker, drops frames while the worker is busy, never blocks rendering.
// Falls back to main-thread inference (still frame-dropping) if the worker cannot start.
import type { VisionResult, Runner } from './core'

export interface VisionStats {
  inferMs: number
  inferP95: number
  fps: number
  dropped: number
  backend: 'worker' | 'main' | 'none'
}

export interface LiveFace {
  points: Float32Array | null
  t: number
}

/** Latest face points for the point cloud (read in render loop without React). */
export const liveFace: LiveFace = { points: null, t: 0 }

export function appBase(): string {
  return new URL(import.meta.env.BASE_URL, location.href).href
}

export async function openCamera(facing: 'user' | 'environment' = 'user'): Promise<MediaStream> {
  return navigator.mediaDevices.getUserMedia({
    audio: false,
    video: { facingMode: facing, width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
  })
}

export class VisionClient {
  stats: VisionStats = { inferMs: 0, inferP95: 0, fps: 0, dropped: 0, backend: 'none' }
  onResult: ((r: VisionResult, now: number) => void) | null = null
  private worker: Worker | null = null
  private runner: Runner | null = null
  private busy = false
  private video: HTMLVideoElement | null = null
  private stopped = false
  private lastSent = 0
  private frameCount = 0
  private frameWindowStart = performance.now()
  private samples: number[] = []
  private handToggle = false
  /** Minimum ms between inferences (30 Hz cap). */
  minInterval = 33

  async init(): Promise<'worker' | 'main'> {
    try {
      await this.initWorker()
      this.stats.backend = 'worker'
    } catch {
      this.worker?.terminate()
      this.worker = null
      const { createRunner } = await import('./core')
      try {
        this.runner = await createRunner({ base: appBase(), useModule: false, delegate: 'GPU' })
      } catch {
        this.runner = await createRunner({ base: appBase(), useModule: false, delegate: 'CPU' })
      }
      this.stats.backend = 'main'
    }
    return this.stats.backend as 'worker' | 'main'
  }

  private initWorker(): Promise<void> {
    return new Promise((resolve, reject) => {
      const w = new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' })
      this.worker = w
      const timer = setTimeout(() => reject(new Error('vision worker timeout')), 20000)
      w.onerror = (e) => {
        clearTimeout(timer)
        reject(new Error(e.message))
      }
      w.onmessage = (e: MessageEvent) => {
        const m = e.data as { type: string; result?: VisionResult | null; message?: string }
        if (m.type === 'ready') {
          clearTimeout(timer)
          w.onmessage = (ev: MessageEvent) => this.onWorkerMessage(ev.data)
          resolve()
        } else if (m.type === 'error') {
          clearTimeout(timer)
          reject(new Error(m.message))
        }
      }
      w.postMessage({ type: 'init', base: appBase() })
    })
  }

  private onWorkerMessage(m: { type: string; result?: VisionResult | null }): void {
    if (m.type !== 'result') return
    this.busy = false
    if (m.result) this.accept(m.result)
  }

  private accept(r: VisionResult): void {
    const now = performance.now()
    this.samples.push(r.inferMs)
    if (this.samples.length > 60) this.samples.shift()
    this.stats.inferMs = this.stats.inferMs ? this.stats.inferMs * 0.9 + r.inferMs * 0.1 : r.inferMs
    const sorted = [...this.samples].sort((a, b) => a - b)
    this.stats.inferP95 = sorted[Math.floor(sorted.length * 0.95)] ?? r.inferMs
    this.frameCount++
    if (now - this.frameWindowStart >= 1000) {
      this.stats.fps = (this.frameCount * 1000) / (now - this.frameWindowStart)
      this.frameCount = 0
      this.frameWindowStart = now
    }
    if (r.points) {
      liveFace.points = r.points
      liveFace.t = now
    }
    this.onResult?.(r, now)
  }

  start(video: HTMLVideoElement): void {
    this.video = video
    this.stopped = false
    const hasRvfc = 'requestVideoFrameCallback' in HTMLVideoElement.prototype
    const step = () => {
      if (this.stopped || !this.video) return
      void this.pump()
      if (hasRvfc) this.video.requestVideoFrameCallback(step)
      else setTimeout(step, this.minInterval)
    }
    if (hasRvfc) video.requestVideoFrameCallback(step)
    else setTimeout(step, this.minInterval)
  }

  private async pump(): Promise<void> {
    const v = this.video
    if (!v || v.readyState < 2) return
    const now = performance.now()
    if (now - this.lastSent < this.minInterval) return
    if (this.busy) {
      this.stats.dropped++
      return
    }
    this.lastSent = now
    this.busy = true
    // Hands run every frame when a hand chapter needs them; otherwise every other frame.
    this.handToggle = !this.handToggle
    const wantHands = this.handsEveryFrame || this.handToggle
    if (this.worker) {
      try {
        const bitmap = await createImageBitmap(v)
        this.worker.postMessage({ type: 'frame', bitmap, ts: now, hands: wantHands }, [bitmap])
      } catch {
        this.busy = false
      }
    } else if (this.runner) {
      // main-thread fallback: run in a macrotask so the current render frame is not delayed
      setTimeout(() => {
        try {
          if (this.runner && this.video) this.accept(this.runner.detect(this.video, performance.now(), wantHands))
        } finally {
          this.busy = false
        }
      }, 0)
    } else {
      this.busy = false
    }
  }

  handsEveryFrame = false

  stop(): void {
    this.stopped = true
    this.video = null
  }

  dispose(): void {
    this.stop()
    this.worker?.terminate()
    this.worker = null
    this.runner?.close()
    this.runner = null
    liveFace.points = null
  }
}
