import { useCallback, useEffect, useRef } from 'react'
import { fetchInbox } from './api'
import { sendIds, unseenSends } from './workspace'
import type { InboxItem } from '../types'

/** Files Claude sends open on their own. What is already in the inbox on
 * load is the baseline and never opens; after that, each `sends` event
 * (the stream also sends one on connect) opens only what is new. Off for
 * anyone but the owner: nothing is fetched at all. Returns the function to
 * call on a `sends` event. */
export function useFileSends(enabled: boolean, onOpen: (item: InboxItem) => void) {
  const seen = useRef<Set<string>>(new Set())
  // Whether the inbox has been read once. Until it has, the next successful
  // read only records what is there, so a failed first read cannot make the
  // whole backlog open.
  const based = useRef(false)
  const baseline = useRef<Promise<void>>(Promise.resolve())
  const open = useRef(onOpen)
  useEffect(() => { open.current = onOpen })

  useEffect(() => {
    if (!enabled) return
    baseline.current = fetchInbox().then(
      ({ items }) => {
        seen.current = sendIds(items)
        based.current = true
      },
      () => {},
    )
  }, [enabled])

  return useCallback(async () => {
    if (!enabled) return
    await baseline.current
    try {
      const { items } = await fetchInbox()
      const fresh = based.current ? unseenSends(items, seen.current) : []
      based.current = true
      seen.current = sendIds(items)
      for (const item of fresh) open.current(item)
    } catch {
      // The next send asks again.
    }
  }, [enabled])
}
