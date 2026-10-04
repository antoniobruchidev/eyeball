import { useEffect, useState } from 'react'
import * as api from './api'

// Matches the server's SSE poll cadence, so an open log pane is never
// more stale than the status dot beside it.
const LOG_REFRESH_MS = 2000

/** The log of service `name`, re-read every two seconds; null until the
 * first read lands. `null` for the name reads nothing — the Services panel
 * passes it while the log is detached, so one log is never polled twice. */
export function useServiceLog(name: string | null): string | null {
  const [logs, setLogs] = useState<string | null>(null)

  // A log belongs to the service it was read from: clearing on the way in
  // is what keeps one service's output from sitting under another's name
  // for the fraction of a second before the first read lands.
  useEffect(() => {
    setLogs(null)
  }, [name])

  // Reads once on selection and then on its own two-second timer. The SSE tick
  // cannot drive this: `event: services` is pushed only when the status
  // fingerprint MOVES, and the fingerprint deliberately excludes everything
  // that changes continuously — so a service that has settled at `up` emits
  // no frames at all, and a log driven by them would freeze on the startup
  // banner for as long as the server keeps running. Watching a live dev
  // server's log while you click around is the thing this pane is for.
  //
  // The interval is cleared when the name changes and on unmount — both
  // fall out of the dependency list plus the cleanup.
  useEffect(() => {
    if (name === null) return
    let cancelled = false
    const read = () => {
      api.fetchServiceLogs(name)
        .then(text => { if (!cancelled) setLogs(text || '(nothing logged yet)') })
        .catch(() => { if (!cancelled) setLogs('could not load the log') })
    }
    read()
    const timer = window.setInterval(read, LOG_REFRESH_MS)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [name])

  return logs
}
