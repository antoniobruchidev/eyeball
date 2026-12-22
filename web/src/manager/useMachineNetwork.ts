import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchSettings } from './api'
import type { Network } from './types'

/** The machine's own address settings, fetched while there is a `reason` to
 * know them, for each one again, and with `load`. `now` is null until they are
 * there, and after a failure. */
export function useMachineNetwork(reason: string | null) {
  const [state, setState] = useState<{ now: Network | null; loading: boolean }>({ now: null, loading: true })
  const latest = useRef(0)

  const load = useCallback(() => {
    const mine = (latest.current += 1)
    const settle = (now: Network | null) => { if (latest.current === mine) setState({ now, loading: false }) }
    setState(({ now }) => ({ now, loading: true }))
    fetchSettings().then(({ network }) => settle(network), () => settle(null))
  }, [])

  useEffect(() => {
    if (reason === null) return
    load()
    return () => { latest.current += 1 }
  }, [reason, load])

  return { ...state, load }
}

export type MachineNetwork = ReturnType<typeof useMachineNetwork>
