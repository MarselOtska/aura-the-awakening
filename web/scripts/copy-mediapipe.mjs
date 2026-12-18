// Copies the MediaPipe vision WASM runtime into public/ so the game works offline
// (no CDN). Runs on postinstall and before build. Only the two needed variants are copied.
import { mkdirSync, copyFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const src = join(root, 'node_modules/@mediapipe/tasks-vision/wasm')
const dst = join(root, 'public/mediapipe/wasm')
mkdirSync(dst, { recursive: true })
for (const f of [
  'vision_wasm_internal.js',
  'vision_wasm_internal.wasm',
  'vision_wasm_module_internal.js',
  'vision_wasm_module_internal.wasm',
]) {
  const from = join(src, f)
  if (existsSync(from)) copyFileSync(from, join(dst, f))
}
const models = join(root, 'public/models')
for (const m of ['face_landmarker.task', 'hand_landmarker.task']) {
  if (!existsSync(join(models, m))) {
    console.warn(`[aura] missing public/models/${m}; run: npm run fetch-models`)
  }
}
