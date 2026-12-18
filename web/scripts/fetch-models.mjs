// Downloads the two MediaPipe model bundles once into public/models (served locally afterwards).
import { mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const out = join(root, 'public/models')
mkdirSync(out, { recursive: true })
const base = 'https://storage.googleapis.com/mediapipe-models'
const files = {
  'face_landmarker.task': `${base}/face_landmarker/face_landmarker/float16/1/face_landmarker.task`,
  'hand_landmarker.task': `${base}/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task`,
}
for (const [name, url] of Object.entries(files)) {
  if (existsSync(join(out, name))) continue
  const res = await fetch(url)
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`)
  writeFileSync(join(out, name), Buffer.from(await res.arrayBuffer()))
  console.log('fetched', name)
}
