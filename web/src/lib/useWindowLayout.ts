import { useCallback, useEffect, useState } from 'react'
import type { RefObject } from 'react'
import {
  clampAll, closePanel, focusPanel, openPanel, readLayout, setRect, writeLayout,
} from './windows'
import type { Bounds, Layout, PanelId, Rect } from './windows'

export function useWindowLayout(canvasRef: RefObject<HTMLElement | null>) {
  const [layout, setLayout] = useState<Layout>(readLayout)
  const [gesture, setGesture] = useState(false)

  const bounds = useCallback((): Bounds => {
    const el = canvasRef.current
    return el
      ? { w: el.clientWidth, h: el.clientHeight }
      : { w: window.innerWidth, h: window.innerHeight }
  }, [canvasRef])

  // Written from an effect, never from inside an updater (see the
  // `advancing` comment in App.tsx for why updaters must stay pure), and
  // held back mid-drag so a resize is one write rather than one per frame.
  useEffect(() => {
    if (!gesture) writeLayout(layout)
  }, [layout, gesture])

  // A stored layout from a bigger screen, or a browser window made smaller,
  // must never leave a title bar out of reach.
  useEffect(() => {
    const onResize = () => setLayout(l => clampAll(l, bounds()))
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [bounds])

  const open = useCallback((id: PanelId) => setLayout(l => openPanel(l, id, bounds())), [bounds])
  const close = useCallback((id: PanelId) => setLayout(l => closePanel(l, id)), [])
  const focus = useCallback((id: PanelId) => setLayout(l => focusPanel(l, id)), [])
  const move = useCallback((id: PanelId, r: Rect) => setLayout(l => setRect(l, id, r)), [])

  return { layout, bounds, open, close, focus, move, gesture, setGesture }
}
