import { useCallback, useEffect, useState } from 'react'
import type { RefObject } from 'react'
import {
  closePanel, focusPanel, isPanel, openPanel, readLayout, setRect, writeLayout,
} from './windows'
import type { Bounds, Layout, PanelId, Rect, WindowId } from './windows'

function measure(el: HTMLElement | null): Bounds {
  return el
    ? { w: el.clientWidth, h: el.clientHeight }
    : { w: window.innerWidth, h: window.innerHeight }
}

export function useWindowLayout(canvasRef: RefObject<HTMLElement | null>) {
  const [layout, setLayout] = useState<Layout>(readLayout)
  const [gesture, setGesture] = useState(false)
  // Every panel opened during this page's life. A docked panel stays
  // mounted (hidden) rather than unmounting, so collapsing Verdict keeps a
  // half-written fail note, Services keeps its tab, and the terminal keeps
  // the session the human picked. Never persisted: a fresh page mounts only
  // what is open, so nothing starts a shell before anyone asks for one.
  // Detached logs are not kept: they hold nothing a remount loses.
  const [mounted, setMounted] = useState<PanelId[]>(() => layout.open.filter(isPanel))
  const [canvas, setCanvas] = useState<Bounds>(() => measure(canvasRef.current))

  const bounds = useCallback(() => measure(canvasRef.current), [canvasRef])

  // Written from an effect, never from inside an updater (see the
  // `advancing` comment in App.tsx for why updaters must stay pure), and
  // held back mid-drag so a resize is one write rather than one per frame.
  useEffect(() => {
    if (!gesture) writeLayout(layout)
  }, [layout, gesture])

  // Only the canvas size is tracked here. Stored rects are what the human
  // chose and are clamped where they are drawn, so snapping the browser to
  // half a screen for a moment cannot shrink a layout for good. The
  // observer also sees the canvas change when the header wraps.
  useEffect(() => {
    const update = () => setCanvas(measure(canvasRef.current))
    update()
    window.addEventListener('resize', update)
    const el = canvasRef.current
    const observer = el && typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(update)
      : null
    if (el) observer?.observe(el)
    return () => {
      window.removeEventListener('resize', update)
      observer?.disconnect()
    }
  }, [canvasRef])

  const open = useCallback((id: WindowId) => {
    setLayout(l => openPanel(l, id, bounds()))
    if (isPanel(id)) setMounted(m => (m.includes(id) ? m : [...m, id]))
  }, [bounds])
  const close = useCallback((id: WindowId) => setLayout(l => closePanel(l, id)), [])
  const focus = useCallback((id: WindowId) => setLayout(l => focusPanel(l, id)), [])
  const move = useCallback((id: WindowId, r: Rect) => setLayout(l => setRect(l, id, r)), [])

  return { layout, mounted, canvas, bounds, open, close, focus, move, gesture, setGesture }
}
