import { useCallback, useLayoutEffect, useRef } from 'react'
import type { RefObject } from 'react'

/** How long buttons have to stand still before a click on them counts. */
export const STILL_MS = 500

/** For buttons that must not take a click meant for what was there before: a
 * card that appears under the pointer, or moves there because of another.
 *
 * Looks at the element's place with every frame, as nothing tells of a move.
 * `shown` changes with what is in the element, and time begins anew. */
export function useStandsStill(element: RefObject<HTMLElement | null>, shown: unknown) {
  const seen = useRef({ place: '', since: 0, at: 0 })
  const pressed = useRef(true)

  const isStill = useCallback(() => {
    const now = performance.now()
    const { x, y, width, height } = element.current!.getBoundingClientRect()
    const place = [x, y, width, height].map(Math.round).join()
    const { current: last } = seen
    // Without frames, as in a hidden page, nobody saw it stand there.
    const since = place !== last.place || now - last.at > STILL_MS ? now : last.since
    seen.current = { place, since, at: now }
    return now - since >= STILL_MS
  }, [element])

  useLayoutEffect(() => { seen.current.place = '' }, [shown])
  // Not a plain effect: that would be undone only after the element has gone.
  useLayoutEffect(() => {
    let frame = 0
    const look = () => {
      isStill()
      frame = requestAnimationFrame(look)
    }
    look()
    return () => cancelAnimationFrame(frame)
  }, [isStill])

  return {
    /** For the element's `onPointerDown`: a click began with it. */
    press: useCallback(() => { pressed.current = isStill() }, [isStill]),
    /** Whether the click that is just handled counts. */
    counts: useCallback(() => {
      const wasStill = pressed.current
      pressed.current = true  // a key clicks without a press
      return isStill() && wasStill
    }, [isStill]),
  }
}
