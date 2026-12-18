import type { GameAction } from '../shared/protocol'

type Listener<T> = (e: T) => void

/** Tiny synchronous typed event bus. */
export interface Bus<T> {
  on(fn: Listener<T>): () => void
  emit(e: T): void
  clear(): void
  readonly size: number
}

export function createBus<T>(): Bus<T> {
  const listeners = new Set<Listener<T>>()
  return {
    on(fn) {
      listeners.add(fn)
      return () => listeners.delete(fn)
    },
    emit(e) {
      for (const fn of [...listeners]) fn(e)
    },
    clear() {
      listeners.clear()
    },
    get size() {
      return listeners.size
    },
  }
}

/** The one game-wide action bus every input adapter emits into. */
export const actions = createBus<GameAction>()
