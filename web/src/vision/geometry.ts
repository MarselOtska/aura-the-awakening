// Pure geometry from MediaPipe landmarks to the protocol's compact summaries.
import type { FacePose, HandSummary } from '../shared/protocol'

export interface P3 {
  x: number
  y: number
  z?: number
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v))
const dist = (a: P3, b: P3) => Math.hypot(a.x - b.x, a.y - b.y)

/** Mirror x for the selfie view (protocol coordinates are already mirrored). */
export const mirror = (p: P3): P3 => ({ x: 1 - p.x, y: p.y, z: p.z })

// Face mesh indices
const NOSE = 1
const FOREHEAD = 10
const CHIN = 152
const CHEEK_L = 234
const CHEEK_R = 454
const EYE_OUT_L = 33
const EYE_OUT_R = 263

/**
 * Head pose from 2D landmark geometry (robust, no matrix decomposition needed).
 * Input landmarks must already be mirrored. yaw + = turned to the player's right, pitch + = looking up.
 */
export function facePoseFromLandmarks(lm: P3[], conf = 1): FacePose | undefined {
  if (lm.length < 455) return undefined
  const nose = lm[NOSE]
  const l = lm[CHEEK_L]
  const r = lm[CHEEK_R]
  const top = lm[FOREHEAD]
  const chin = lm[CHIN]
  const width = Math.max(1e-4, Math.abs(r.x - l.x))
  const height = Math.max(1e-4, Math.abs(chin.y - top.y))
  const cx = (l.x + r.x) / 2
  const cy = top.y + height * 0.52
  const yaw = Math.asin(Math.max(-1, Math.min(1, ((nose.x - cx) / width) * 2))) * 0.9
  const pitch = -Math.asin(Math.max(-1, Math.min(1, ((nose.y - cy) / height) * 2.4))) * 0.9
  const eL = lm[EYE_OUT_L]
  const eR = lm[EYE_OUT_R]
  const roll = Math.atan2(eR.y - eL.y, eR.x - eL.x)
  return { yaw, pitch, roll, nose: [nose.x, nose.y], conf }
}

// Hand indices
const WRIST = 0
const THUMB_TIP = 4
const INDEX_MCP = 5
const INDEX_TIP = 8
const MIDDLE_MCP = 9
const PINKY_MCP = 17
const TIPS = [8, 12, 16, 20]

/** Pinch 0..1 (1 = thumb and index touching) and openness 0..1 (1 = flat open palm). Landmarks mirrored. */
export function handSummary(lm: P3[], label: string, score: number): HandSummary | undefined {
  if (lm.length < 21) return undefined
  const scale = Math.max(1e-4, dist(lm[WRIST], lm[MIDDLE_MCP]))
  const pinchD = dist(lm[THUMB_TIP], lm[INDEX_TIP]) / scale
  const pinch = clamp01(1 - (pinchD - 0.18) / 0.5)
  const spread = TIPS.reduce((s, i) => s + dist(lm[i], lm[WRIST]), 0) / TIPS.length / scale
  const openness = clamp01((spread - 1.0) / 0.9)
  const palmPts = [lm[WRIST], lm[INDEX_MCP], lm[MIDDLE_MCP], lm[PINKY_MCP]]
  const palm: [number, number] = [
    palmPts.reduce((s, p) => s + p.x, 0) / 4,
    palmPts.reduce((s, p) => s + p.y, 0) / 4,
  ]
  // MediaPipe labels handedness assuming a mirrored image; our input frame is not mirrored, so swap.
  const side: 'L' | 'R' = label.toLowerCase().startsWith('l') ? 'R' : 'L'
  return { side, pinch, openness, tip: [lm[INDEX_TIP].x, lm[INDEX_TIP].y], palm, conf: score }
}

/** Pack the first 468 face points (mirrored) into xyz floats for the point cloud. */
export function packFacePoints(lm: P3[], out = new Float32Array(468 * 3)): Float32Array {
  const n = Math.min(468, lm.length)
  for (let i = 0; i < n; i++) {
    out[i * 3] = lm[i].x
    out[i * 3 + 1] = lm[i].y
    out[i * 3 + 2] = lm[i].z ?? 0
  }
  return out
}
