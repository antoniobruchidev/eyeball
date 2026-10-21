import { useCallback, useEffect, useRef, useState } from 'react'
import { listSessions } from './terminal'
import { newHandoffTabs } from './terminalTabs'
import type { TerminalSession } from '../types'

/** Watches the tab list for handoff tabs Claude opened, so the Terminal
 * window can open by itself (it may be closed, hence not mounted, so the
 * panel cannot be the one to notice). `tick` moves on every `terminals`
 * event for the panel to re-read its list; `onEvent` is the event handler.
 *
 * The first listing is the baseline: tabs already there are not news, except
 * a handoff still waiting for its Enter, which the owner has not seen yet. A
 * listing overtaken by a later one is dropped, or an old list would make a
 * tab already seen look new again. */
export function useHandoffWatch(enabled: boolean, open: () => void) {
  const [tick, setTick] = useState(0)
  const seen = useRef<TerminalSession[] | null>(null)
  const seq = useRef(0)
  const openRef = useRef(open)
  openRef.current = open

  const read = useCallback(() => {
    seq.current += 1
    const mine = seq.current
    listSessions().then(list => {
      if (mine !== seq.current) return
      const before = seen.current
      seen.current = list
      const fresh = before
        ? newHandoffTabs(before, list)
        : list.filter(s => s.handoff?.state === 'waiting')
      if (fresh.length > 0) openRef.current()
    }).catch(() => {})
  }, [])

  useEffect(() => { if (enabled) read() }, [enabled, read])

  const onEvent = useCallback(() => {
    setTick(t => t + 1)
    read()
  }, [read])
  return { tick, onEvent }
}
