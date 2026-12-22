import { useCallback, useLayoutEffect, useRef } from 'react'

const SETTLE_MS = 500

/** Whether `shown` has been on screen long enough for a click on it to be
 * meant for it. A button that takes the place of the one just pressed would
 * otherwise get the second half of a double click. */
export function useSettled(shown?: unknown): () => boolean {
  const since = useRef(Infinity)
  useLayoutEffect(() => { since.current = performance.now() }, [shown])
  return useCallback(() => performance.now() - since.current >= SETTLE_MS, [])
}
