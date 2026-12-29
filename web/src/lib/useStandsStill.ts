import { useCallback, useLayoutEffect, useRef } from 'react'
import type { MouseEvent, RefObject } from 'react'

/** How long a button has to stand still before a click on it counts. */
export const STILL_MS = 500
/** How far apart the points of a button are that are looked at, at most. A window is larger than that, so none can
 * cover a place without covering a point next to it. */
const APART = 16

interface Seen {
  place: string
  /** Since when each point has been in sight, by row and column. */
  since: number[][]
}

/** For buttons that must not take a click meant for something else: a card
 * that appears under the pointer, moves there because of another, or comes
 * out from under a window that the click has closed.
 *
 * Looks at every button in `element` with each frame, as nothing tells of a
 * move or a cover. Each point of a button has a time of its own, and a click
 * counts by the points around it: one that is partly covered, or scrolled
 * partly out of a low window, can be used where it is in sight. */
export function useStandsStill(element: RefObject<HTMLElement | null>) {
  const seen = useRef(new Map<HTMLButtonElement, Seen>())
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
      const goesOn = last?.place === place && !paused
      // A point that is not in sight starts anew with each look.
      const since = pointsAlong(y, height).map((pointY, row) => pointsAlong(x, width).map((pointX, column) =>
        goesOn && isOnTop(element.current!, pointX, pointY) ? last.since[row][column] : now))
      seen.current.set(button, { place, since })
    }
  }, [element])

  /** Without a place, as for a key: the middle. */
  const isStill = useCallback((target: EventTarget, place?: { clientX: number; clientY: number }) => {
    look()
    const button = target instanceof Element ? target.closest('button') : null
    const since = button && seen.current.get(button)?.since
    if (!since) return false
    const { x, y, width, height } = button.getBoundingClientRect()
    const rows = around(place?.clientY ?? y + height / 2, pointsAlong(y, height))
    const columns = around(place?.clientX ?? x + width / 2, pointsAlong(x, width))
    const now = performance.now()
    return rows.every(row => columns.every(column => now - since[row][column] >= STILL_MS))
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
    press: useCallback((event: MouseEvent) => { pressed.current = isStill(event.target, event) }, [isStill]),
    /** Whether a click on one of the buttons counts. */
    counts: useCallback((event: MouseEvent) => {
      const wasStill = pressed.current
      pressed.current = true  // a key clicks without a press
      return isStill(event.currentTarget, event.detail ? event : undefined) && wasStill
    }, [isStill]),
  }
}

/** From edge to edge, each just inside. */
function pointsAlong(start: number, length: number): number[] {
  const inside = Math.max(length - 2, 0)
  const steps = Math.max(Math.ceil(inside / APART), 1)
  return Array.from({ length: steps + 1 }, (_, i) => start + 1 + i * inside / steps)
}

/** Which of the points are the nearest on both sides of a place. */
function around(place: number, points: number[]): number[] {
  const after = points.findIndex(point => point >= place)
  return after < 0 ? [points.length - 1] : [Math.max(after - 1, 0), after]
}

/** Whether that place shows `element`, in the window the owner is using. The
 * page is not told whether another program's window covers it. */
function isOnTop(element: HTMLElement, x: number, y: number): boolean {
  if (!document.hasFocus()) return false
  if (!document.elementFromPoint) return true  // jsdom, which lays nothing out
  return element.contains(document.elementFromPoint(x, y))
}
