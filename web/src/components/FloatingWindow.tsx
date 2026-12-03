import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { EDGES, clampRect, dragRect } from '../lib/windows'
import type { Bounds, Edge, Rect } from '../lib/windows'
import { CrashBoundary } from './CrashBoundary'

interface Props {
  title: string
  rect: Rect
  z: number
  /** CSS zoom for the content. Omitted for content that must not be
   * scaled: the page under review, and xterm, which measures its own cells. */
  zoom?: number
  /** Docked: still mounted so its state survives, but not drawn. */
  hidden?: boolean
  bounds: () => Bounds
  onFocus: () => void
  onClose: () => void
  /** What the collapse button says it does; `Collapse <title>` by default. */
  closeLabel?: string
  onRect: (r: Rect) => void
  /** True from pointerdown to pointerup of a drag or resize. App uses it to
   * raise the shield that stops the preview iframe eating pointer events. */
  onGesture: (active: boolean) => void
  children: ReactNode
}

export function FloatingWindow({
  title, rect, z, zoom, hidden, bounds, onFocus, onClose, closeLabel, onRect, onGesture,
  children,
}: Props) {
  const start = (edge: Edge, event: ReactPointerEvent) => {
    if (event.button !== 0) return
    event.preventDefault()
    const sx = event.clientX
    const sy = event.clientY
    const from = rect
    onGesture(true)
    // `up` also runs on pointercancel and on a move with no button held: a
    // release that happened somewhere this page never saw (alt-tab, a
    // context menu) would otherwise leave the window glued to the cursor
    // and the shield up, swallowing the next click.
    const move = (moved: PointerEvent) => {
      if (moved.buttons === 0) { up(); return }
      onRect(clampRect(dragRect(from, edge, moved.clientX - sx, moved.clientY - sy), bounds()))
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', up)
      onGesture(false)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', up)
  }

  return (
    <section
      className="window"
      aria-label={title}
      style={{
        left: rect.x, top: rect.y, width: rect.w, height: rect.h, zIndex: z,
        display: hidden ? 'none' : undefined,
      }}
      onPointerDownCapture={onFocus}
    >
      <header className="window-bar" onPointerDown={e => start('move', e)}>
        <span className="window-title">{title}</span>
        <button
          className="window-close"
          aria-label={closeLabel ?? `Collapse ${title}`}
          title={closeLabel}
          onPointerDown={e => e.stopPropagation()}
          onClick={onClose}
        >–</button>
      </header>
      <div className="window-body">
        <div className="window-content" style={zoom === undefined ? undefined : { zoom }}>
          <CrashBoundary what={title}>{children}</CrashBoundary>
        </div>
      </div>
      {EDGES.map(edge => (
        <div
          key={edge}
          className={`window-edge window-edge--${edge}`}
          onPointerDown={e => start(edge, e)}
        />
      ))}
    </section>
  )
}
