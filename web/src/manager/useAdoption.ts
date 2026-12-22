import { useCallback, useEffect, useRef, useState } from 'react'
import { hasToken, LockedError, subscribe, UnlockError } from '../lib/terminalLock'
import { fetchAdoption } from './api'
import type { Adoption } from './types'
import { REFRESH_MS, usePolled } from './usePolled'

const MOVING_MS = 1000
/** With nothing going on and nobody looking: each answer makes the manager ask
 * systemd about every service. */
const QUIET_MS = 30_000

/** Only the terminal password helps, so asking again by itself does not. */
const isRefusal = (problem: unknown) => problem instanceof LockedError || problem instanceof UnlockError

/** The services the owner set up by hand, and their move to the manager.
 *
 * `value` is what the server last said, also while it is `locked`. What has
 * been ticked is kept here, so that it outlasts the dialog. */
export function useAdoption(looking: boolean, onResult: () => Promise<unknown>) {
  const { value, problem, refresh } = usePolled(fetchAdoption, true, (value, problem) => {
    if (isRefusal(problem)) return null
    if (value?.busy) return MOVING_MS
    return looking || value?.problem ? REFRESH_MS : QUIET_MS
  })
  const locked = isRefusal(problem)
  /** The lines of `drops` that were accepted, and the common settings, as JSON. */
  const [accepted, setAccepted] = useState<ReadonlySet<string>>(new Set())
  const [forMachine, setForMachine] = useState<string | null>(null)

  // A batch was accepted, and this is still the answer from before it.
  const latest = useRef(value)
  useEffect(() => { latest.current = value })
  const [before, setBefore] = useState<Adoption | null>(null)
  const markStarted = useCallback(() => setBefore(latest.current), [])

  // An unlock anywhere on the page opens this as well.
  useEffect(() => subscribe(() => { if (hasToken()) void refresh() }), [refresh])
  useEffect(() => { if (looking) void refresh() }, [looking, refresh])

  const outcome = JSON.stringify(value && [value.problem, Object.entries(value.results).map(([unit, r]) => [unit, r.moved])])
  useEffect(() => { if (outcome !== 'null' && outcome !== '[null,[]]') void onResult() }, [outcome, onResult])

  /** As `refresh`, but it fails where that would only note the problem. */
  const load = useCallback(async () => {
    await fetchAdoption()
    await refresh()
  }, [refresh])

  return {
    value, problem, locked, refresh, load, accepted, setAccepted, forMachine, setForMachine, markStarted,
    /** By the last that is known. */
    moving: value !== null && (value.busy || value === before),
    /** Known to have nothing to show. */
    nothing: value !== null && !value.busy && value.units.length === 0 && value.units_error === null
      && value.problem === null && Object.keys(value.results).length === 0,
  }
}

export type AdoptionState = ReturnType<typeof useAdoption>
