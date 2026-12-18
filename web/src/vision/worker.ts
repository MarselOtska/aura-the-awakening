// Vision Web Worker: receives ImageBitmaps, runs MediaPipe off the main thread, replies with summaries.
import { createRunner, type Runner } from './core'

type InMsg =
  | { type: 'init'; base: string }
  | { type: 'frame'; bitmap: ImageBitmap; ts: number; hands: boolean }

const ctx = self as unknown as {
  postMessage(m: unknown, transfer?: Transferable[]): void
  onmessage: ((e: MessageEvent<InMsg>) => void) | null
}

let runner: Runner | null = null

ctx.onmessage = async (e) => {
  const m = e.data
  if (m.type === 'init') {
    try {
      try {
        runner = await createRunner({ base: m.base, useModule: true, delegate: 'GPU', canvas: new OffscreenCanvas(1, 1) })
      } catch {
        runner = await createRunner({ base: m.base, useModule: true, delegate: 'CPU' })
      }
      ctx.postMessage({ type: 'ready' })
    } catch (err) {
      ctx.postMessage({ type: 'error', message: String(err) })
    }
    return
  }
  if (m.type === 'frame') {
    if (!runner) {
      m.bitmap.close()
      ctx.postMessage({ type: 'result', result: null })
      return
    }
    try {
      const r = runner.detect(m.bitmap, m.ts, m.hands)
      m.bitmap.close()
      ctx.postMessage({ type: 'result', result: r }, r.points ? [r.points.buffer] : [])
    } catch (err) {
      m.bitmap.close()
      ctx.postMessage({ type: 'result', result: null, error: String(err) })
    }
  }
}
