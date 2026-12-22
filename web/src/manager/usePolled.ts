import { useCallback, useEffect, useRef, useState } from 'react'

export const REFRESH_MS = 3000
/** A request nobody answers must not hold up the ones after it. */
const GIVE_UP_MS = 30_000

/** What `fetch` answers, null before it did, asked again every few seconds while the page is visible.
 *
 * One request at a time: a tick waits for the one under way, and `refresh`
 * (after an action) replaces it, as that one may have looked before the
 * action was done. Only the last one's answer counts. A failure leaves the
 * value as it was. The promise of `refresh` settles once the value is as new as
 * the call, or could not be fetched; it never rejects. While it is not
 * `wanted` there is no value and nothing is asked. */
export function usePolled<T>(fetch: (signal: AbortSignal) => Promise<T>, wanted = true) {
  const [value, setValue] = useState<T | null>(null)
  const [problem, setProblem] = useState<unknown>(null)
  const running = useRef<AbortController | null>(null)
  const latest = useRef<Promise<void>>(Promise.resolve())

  const refresh = useCallback((): Promise<void> => {
    running.current?.abort()
    const own = new AbortController()
    running.current = own
    const timer = setTimeout(() => own.abort(), GIVE_UP_MS)

    async function load() {
      let settle: () => void
      try {
        const fresh = await fetch(own.signal)
        settle = () => { setValue(fresh); setProblem(null) }
      } catch (e) {
        settle = () => setProblem(e)
      }
      clearTimeout(timer)
      if (running.current === own) {
        running.current = null
        settle()
      } else if (latest.current !== done) {
        await latest.current
      }
    }

    const done: Promise<void> = load()
    latest.current = done
    return done
  }, [fetch])

  useEffect(() => {
    if (!wanted) return
    void refresh()
    const tick = setInterval(() => {
      if (!document.hidden && running.current === null) void refresh()
    }, REFRESH_MS)
    const onVisible = () => { if (!document.hidden) void refresh() }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(tick)
      document.removeEventListener('visibilitychange', onVisible)
      running.current?.abort()
      running.current = null
      setValue(null)
      setProblem(null)
    }
  }, [refresh, wanted])

  return { value, problem, refresh }
}
