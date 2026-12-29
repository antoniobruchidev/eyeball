import { useCallback, useLayoutEffect, useRef } from 'react'
import type { MouseEvent, RefObject } from 'react'

/** How long a button has to stand still before a click on it counts. */
export const STILL_MS = 500

/** For buttons that must not take a click meant for something else: a card
 * that appears under the pointer, moves there because of another, or comes
 * out from under a window that the click has closed.
 *
 * Looks at every button in `element` with each frame, as nothing tells of a
 * move or a cover. Each has a time of its own: in a low window one can be in
 * sight without the other. */
export function useStandsStill(element: RefObject<HTMLElement | null>) {
  const seen = useRef(new Map<HTMLButtonElement, { place: string; since: number }>())
  const lastLook = useRef(0)
  const pressed = useRef(true)

  const look = useCallback(() => {
    const now = performance.now()
    // Without frames, as in a hidden page, nobody saw them stand there.
    const paused = now - lastLook.current > STILL_MS
    lastLook.current = now
    const before = seen.current
    seen.current = new Map()
    for (const button of element.current?.querySelectorAll('button') ?? []) {
      const { x, y, width, height } = button.getBoundingClientRect()
      const place = [x, y, width, height].map(Math.round).join()
      const last = before.get(button)
      const goesOn = last?.place === place && !paused && isOnTop(element.current!, x + width / 2, y + height / 2)
      seen.current.set(button, { place, since: goesOn ? last.since : now })
    }
  }, [element])

  const isStill = useCallback((target: EventTarget) => {
    look()
    const button = target instanceof Element ? target.closest('button') : null
    const since = button && seen.current.get(button)?.since
    return typeof since === 'number' && performance.now() - since >= STILL_MS
  }, [look])

  // Not a plain effect: that would be undone only after the element has gone.
  useLayoutEffect(() => {
    let frame = 0
    const again = () => {
      look()
      frame = requestAnimationFrame(again)
    }
    again()
    return () => cancelAnimationFrame(frame)
  }, [look])

  return {
    /** For the element's `onPointerDown`: a click begins with it. */
    press: useCallback((event: MouseEvent) => { pressed.current = isStill(event.target) }, [isStill]),
    /** Whether a click on one of the buttons counts. */
    counts: useCallback((event: MouseEvent) => {
      const wasStill = pressed.current
      pressed.current = true  // a key clicks without a press
      return isStill(event.currentTarget) && wasStill
    }, [isStill]),
  }
}

/** Whether that place shows `element`, in the window the owner is using. The
 * page is not told whether another program's window covers it. */
function isOnTop(element: HTMLElement, x: number, y: number): boolean {
  if (!document.hasFocus()) return false
  if (!document.elementFromPoint) return true  // jsdom, which lays nothing out
  return element.contains(document.elementFromPoint(x, y))
}
