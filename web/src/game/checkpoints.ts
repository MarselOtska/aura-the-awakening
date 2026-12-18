import type { KV } from './storage'

export const CHAPTER_COUNT = 5
export const CHECKPOINT_KEY = 'aura.checkpoint.v1'

export interface Checkpoint {
  chapter: number // 1..5: chapter to resume at
  completed: number[] // chapters finished
  finished: boolean // saw the ending
  updatedAt: number
}

export const emptyCheckpoint = (): Checkpoint => ({ chapter: 1, completed: [], finished: false, updatedAt: 0 })

export function loadCheckpoint(kv: KV): Checkpoint {
  try {
    const raw = kv.get(CHECKPOINT_KEY)
    if (!raw) return emptyCheckpoint()
    const c = JSON.parse(raw) as Partial<Checkpoint>
    const chapter = Number.isInteger(c.chapter) && c.chapter! >= 1 && c.chapter! <= CHAPTER_COUNT ? c.chapter! : 1
    return {
      chapter,
      completed: Array.isArray(c.completed) ? c.completed.filter((n) => Number.isInteger(n) && n >= 1 && n <= CHAPTER_COUNT) : [],
      finished: !!c.finished,
      updatedAt: typeof c.updatedAt === 'number' ? c.updatedAt : 0,
    }
  } catch {
    return emptyCheckpoint()
  }
}

export function saveCheckpoint(kv: KV, c: Checkpoint): void {
  try {
    kv.set(CHECKPOINT_KEY, JSON.stringify(c))
  } catch {
    /* non-fatal */
  }
}

/** Checkpoint after completing `chapter`. */
export function completeChapter(c: Checkpoint, chapter: number, now: number): Checkpoint {
  const completed = [...new Set([...c.completed, chapter])].sort((a, b) => a - b)
  const finished = chapter >= CHAPTER_COUNT || c.finished
  return { chapter: Math.min(CHAPTER_COUNT, chapter + 1), completed, finished, updatedAt: now }
}

export const hasProgress = (c: Checkpoint) => c.completed.length > 0 || c.chapter > 1
