// DOM adapters: keyboard, mouse and touch (pointer events). They only translate DOM events through the
// pure normalizers and emit on the action bus.
import { actions } from './bus'
import { KeyboardAim, keyToActions, pointerToAim } from './normalize'
import { bindingForCode } from './bindings'
import { input } from './store'
import type { Source } from '../shared/protocol'

export interface KeyHooks {
  onAssist?: () => void
  onMute?: () => void
  onCaptions?: () => void
}

export function attachKeyboard(target: Window, hooks: KeyHooks = {}): () => void {
  const aim = new KeyboardAim()
  let raf = 0
  let last = performance.now()
  let wasActive = false

  const isTyping = (e: KeyboardEvent) => {
    const el = e.target as HTMLElement | null
    return !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)
  }
  const onButton = (e: KeyboardEvent) => {
    const el = e.target as HTMLElement | null
    return !!el && (el.tagName === 'BUTTON' || el.tagName === 'A' || el.getAttribute('role') === 'button')
  }

  const loop = () => {
    const now = performance.now()
    const dt = Math.min(0.05, (now - last) / 1000)
    last = now
    const active = aim.active
    if (active || wasActive) {
      // continue from wherever the cursor currently is (another source may have moved it)
      if (!wasActive) {
        const a = input.getState().aim
        aim.setPosition(a.x, a.y)
      }
      for (const a of aim.tick(dt, wasActive)) actions.emit(a)
    }
    wasActive = active
    raf = requestAnimationFrame(loop)
  }
  raf = requestAnimationFrame(loop)

  const down = (e: KeyboardEvent) => {
    if (isTyping(e)) return
    const b = bindingForCode(e.code)
    if (!b) return
    // Space/Enter on a focused button keep their native meaning.
    if (onButton(e) && (b.id === 'select' || b.id === 'confirm')) return
    if (aim.setKey(e.code, true)) {
      e.preventDefault()
      return
    }
    if (e.repeat) return
    if (b.id === 'assist') return hooks.onAssist?.()
    if (b.id === 'mute') return hooks.onMute?.()
    if (b.id === 'captions') return hooks.onCaptions?.()
    if (b.id === 'select' || b.id === 'back') e.preventDefault()
    for (const a of keyToActions(e.code, true, false)) actions.emit(a)
  }
  const up = (e: KeyboardEvent) => {
    if (aim.setKey(e.code, false)) return
    const b = bindingForCode(e.code)
    if (!b) return
    if (onButton(e) && (b.id === 'select' || b.id === 'confirm')) return
    for (const a of keyToActions(e.code, false, false)) actions.emit(a)
  }
  const blur = () => {
    for (const code of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']) aim.setKey(code, false)
  }
  target.addEventListener('keydown', down)
  target.addEventListener('keyup', up)
  target.addEventListener('blur', blur)
  return () => {
    cancelAnimationFrame(raf)
    target.removeEventListener('keydown', down)
    target.removeEventListener('keyup', up)
    target.removeEventListener('blur', blur)
  }
}

/** Mouse and touch on the game surface via pointer events. Drag = grab, click/tap = select. */
export function attachPointer(el: HTMLElement): () => void {
  let downId: number | null = null
  const src = (e: PointerEvent): Source => (e.pointerType === 'mouse' ? 'mouse' : 'touch')
  const pos = (e: PointerEvent) => pointerToAim(e.clientX, e.clientY, el.getBoundingClientRect())

  const move = (e: PointerEvent) => {
    const [x, y] = pos(e)
    actions.emit({ kind: 'aim', x, y, source: src(e), conf: 1 })
    if (downId === e.pointerId) {
      actions.emit({ kind: 'grab', phase: 'move', x, y, z: 0, source: src(e) })
      actions.emit({ kind: 'steer', x, y, source: src(e) })
    }
  }
  const down = (e: PointerEvent) => {
    if (e.button !== 0) return
    downId = e.pointerId
    el.setPointerCapture?.(e.pointerId)
    const [x, y] = pos(e)
    actions.emit({ kind: 'aim', x, y, source: src(e), conf: 1 })
    actions.emit({ kind: 'select', phase: 'start', source: src(e) })
    actions.emit({ kind: 'grab', phase: 'start', x, y, z: 0, source: src(e) })
  }
  const up = (e: PointerEvent) => {
    if (downId !== e.pointerId) return
    downId = null
    const [x, y] = pos(e)
    actions.emit({ kind: 'select', phase: 'end', source: src(e) })
    actions.emit({ kind: 'grab', phase: 'end', x, y, z: 0, source: src(e) })
    if (e.pointerType !== 'mouse') actions.emit({ kind: 'steer', x: 0, y: 0, source: src(e) })
  }
  el.addEventListener('pointermove', move)
  el.addEventListener('pointerdown', down)
  el.addEventListener('pointerup', up)
  el.addEventListener('pointercancel', up)
  return () => {
    el.removeEventListener('pointermove', move)
    el.removeEventListener('pointerdown', down)
    el.removeEventListener('pointerup', up)
    el.removeEventListener('pointercancel', up)
  }
}
