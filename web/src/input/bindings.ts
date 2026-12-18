// The single source of truth for keyboard bindings. Tests assert every essential action has one.
import type { ActionKind } from '../shared/protocol'

export type BindingId =
  | 'aim-up'
  | 'aim-down'
  | 'aim-left'
  | 'aim-right'
  | 'select'
  | 'push'
  | 'boost'
  | 'confirm'
  | 'back'
  | 'pause'
  | 'assist'
  | 'mute'
  | 'captions'

export interface Binding {
  id: BindingId
  /** GameAction kinds this binding produces. */
  produces: ActionKind[]
  keys: string[] // KeyboardEvent.code values
  label: string
}

export const BINDINGS: readonly Binding[] = [
  { id: 'aim-up', produces: ['aim', 'steer'], keys: ['ArrowUp', 'KeyW'], label: 'Aim / steer up' },
  { id: 'aim-down', produces: ['aim', 'steer'], keys: ['ArrowDown', 'KeyS'], label: 'Aim / steer down' },
  { id: 'aim-left', produces: ['aim', 'steer'], keys: ['ArrowLeft', 'KeyA'], label: 'Aim / steer left' },
  { id: 'aim-right', produces: ['aim', 'steer'], keys: ['ArrowRight', 'KeyD'], label: 'Aim / steer right' },
  { id: 'select', produces: ['select', 'grab'], keys: ['Space'], label: 'Select / hold to grab' },
  { id: 'push', produces: ['push'], keys: ['KeyE'], label: 'Push' },
  { id: 'boost', produces: ['boost'], keys: ['ShiftLeft', 'ShiftRight'], label: 'Boost' },
  { id: 'confirm', produces: ['confirm'], keys: ['Enter', 'NumpadEnter'], label: 'Confirm' },
  { id: 'back', produces: ['back'], keys: ['Backspace'], label: 'Back' },
  { id: 'pause', produces: ['pause'], keys: ['Escape', 'KeyP'], label: 'Pause' },
  { id: 'assist', produces: [], keys: ['KeyT'], label: 'Toggle assist' },
  { id: 'mute', produces: [], keys: ['KeyM'], label: 'Mute' },
  { id: 'captions', produces: [], keys: ['KeyC'], label: 'Captions' },
]

/** Essential gameplay actions: each must be reachable from the keyboard. */
export const ESSENTIAL_ACTIONS: readonly ActionKind[] = [
  'aim',
  'select',
  'grab',
  'push',
  'steer',
  'boost',
  'confirm',
  'back',
  'pause',
]

const byCode = new Map<string, Binding>()
for (const b of BINDINGS) for (const k of b.keys) byCode.set(k, b)

export function bindingForCode(code: string): Binding | undefined {
  return byCode.get(code)
}

export function keysFor(id: BindingId): string[] {
  return BINDINGS.find((b) => b.id === id)?.keys ?? []
}

/** Human label for a key code, e.g. "KeyW" -> "W", "ArrowUp" -> "Up". */
export function keyLabel(code: string): string {
  if (code.startsWith('Key')) return code.slice(3)
  if (code.startsWith('Arrow')) return code.slice(5)
  if (code.startsWith('Shift')) return 'Shift'
  if (code === 'Escape') return 'Esc'
  if (code === 'NumpadEnter') return 'Enter'
  return code
}
