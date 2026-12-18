// localStorage with try/catch everywhere: private mode, blocked storage and quota errors are non-fatal.

export interface KV {
  get(key: string): string | null
  set(key: string, value: string): void
  remove(key: string): void
}

export function safeStorage(): KV {
  const mem = new Map<string, string>()
  const ls = (): Storage | null => {
    try {
      return typeof localStorage !== 'undefined' ? localStorage : null
    } catch {
      return null
    }
  }
  return {
    get(k) {
      try {
        return ls()?.getItem(k) ?? mem.get(k) ?? null
      } catch {
        return mem.get(k) ?? null
      }
    },
    set(k, v) {
      mem.set(k, v)
      try {
        ls()?.setItem(k, v)
      } catch {
        /* memory fallback */
      }
    },
    remove(k) {
      mem.delete(k)
      try {
        ls()?.removeItem(k)
      } catch {
        /* ignore */
      }
    },
  }
}

export function memoryStorage(): KV {
  const m = new Map<string, string>()
  return { get: (k) => m.get(k) ?? null, set: (k, v) => void m.set(k, v), remove: (k) => void m.delete(k) }
}
