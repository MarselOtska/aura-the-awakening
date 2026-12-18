// Shared MediaPipe runner used both inside the worker and on the main thread fallback.
import { FaceLandmarker, FilesetResolver, HandLandmarker } from '@mediapipe/tasks-vision'
import type { FacePose, HandSummary } from '../shared/protocol'
import { facePoseFromLandmarks, handSummary, mirror, packFacePoints } from './geometry'

export interface VisionResult {
  face?: FacePose
  hands?: HandSummary[]
  points?: Float32Array
  inferMs: number
}

export interface Runner {
  detect(frame: ImageBitmap | HTMLVideoElement, ts: number, wantHands: boolean): VisionResult
  close(): void
}

export interface RunnerConfig {
  base: string // absolute URL of the app base, e.g. https://host/aura/
  useModule: boolean
  delegate: 'GPU' | 'CPU'
  canvas?: OffscreenCanvas | HTMLCanvasElement
}

export async function createRunner(cfg: RunnerConfig): Promise<Runner> {
  const fileset = await FilesetResolver.forVisionTasks(new URL('mediapipe/wasm', cfg.base).href, cfg.useModule)
  const common = { delegate: cfg.delegate }
  const face = await FaceLandmarker.createFromOptions(fileset, {
    baseOptions: { modelAssetPath: new URL('models/face_landmarker.task', cfg.base).href, ...common },
    runningMode: 'VIDEO',
    numFaces: 1,
    canvas: cfg.canvas,
  })
  const hands = await HandLandmarker.createFromOptions(fileset, {
    baseOptions: { modelAssetPath: new URL('models/hand_landmarker.task', cfg.base).href, ...common },
    runningMode: 'VIDEO',
    numHands: 2,
    canvas: cfg.canvas,
  })
  let lastTs = 0
  return {
    detect(frame, ts, wantHands) {
      const t0 = performance.now()
      const stamp = Math.max(lastTs + 1, Math.round(ts))
      lastTs = stamp
      const out: VisionResult = { inferMs: 0 }
      const fr = face.detectForVideo(frame, stamp)
      const lm = fr.faceLandmarks[0]
      if (lm) {
        const m = lm.map(mirror)
        out.face = facePoseFromLandmarks(m, 0.95)
        out.points = packFacePoints(m)
      }
      if (wantHands) {
        const hr = hands.detectForVideo(frame, stamp)
        out.hands = []
        hr.landmarks.forEach((hl, i) => {
          const cat = hr.handedness[i]?.[0]
          const s = handSummary(hl.map(mirror), cat?.categoryName ?? 'Right', cat?.score ?? 0.5)
          if (s) out.hands!.push(s)
        })
      }
      out.inferMs = performance.now() - t0
      return out
    },
    close() {
      face.close()
      hands.close()
    },
  }
}
