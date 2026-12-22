import type { Adoption } from './types'

/** The notice about services set up by hand: what it says of the last moves,
 * and what the owner has put away in this browser. */

const KEY = 'eyeball.manager.services-dismissed'

export interface Dismissed {
  /** The services that were there. */
  units: string[]
  /** The results that were shown, each move by itself. */
  results: string[]
}

const NOTHING: Dismissed = { units: [], results: [] }

export function readDismissed(): Dismissed {
  try {
    const { units, results } = JSON.parse(localStorage.getItem(KEY) ?? '{}') as Partial<Dismissed>
    return Array.isArray(units) && Array.isArray(results) ? { units, results } : NOTHING
  } catch {
    return NOTHING
  }
}

export function writeDismissed(now: Dismissed) {
  // Without storage it comes back with the next visit.
  try { localStorage.setItem(KEY, JSON.stringify(now)) } catch { /* as said */ }
}

const resultId = (unit: string, at: number) => `${unit} ${at}`

export function allOf({ units, results }: Adoption): Dismissed {
  return {
    units: units.map(({ unit }) => unit).sort(),
    results: Object.entries(results).map(([unit, { at }]) => resultId(unit, at)),
  }
}

export const services = (count: number) => `${count} ${count === 1 ? 'service' : 'services'}`

const found = (count: number, more = '') =>
  `${count}${more} existing Eyeball ${count === 1 ? 'service' : 'services'} found`

/** What to say of services that are there and of moves that are over; null if
 * the owner has put all of it away. */
export function noticeOf(value: Adoption, dismissed: Dismissed): { text: string; ended: boolean } | null {
  const fresh = Object.entries(value.results)
    .filter(([unit, { at }]) => !dismissed.results.includes(resultId(unit, at))).map(([, result]) => result)
  if (fresh.length === 0) {
    const same = allOf(value).units.join() === dismissed.units.join()
    return value.units.length === 0 || same ? null : { text: found(value.units.length), ended: false }
  }

  const moved = fresh.filter(result => result.moved)
  const kept = fresh.length - moved.length
  let text = `${services(moved.length)} moved`
  if (kept > 0 && moved.length > 0) {
    text = `${moved.length} moved, ${kept} kept ${kept === 1 ? 'its old service' : 'their old services'}`
  } else if (kept > 0) {
    text = `${kept} not moved: the old ${kept === 1 ? 'service was' : 'services were'} kept`
  }
  if (moved.some(({ message }) => message !== null)) text += ', with something left to do'
  const others = value.units.filter(({ unit }) => !Object.hasOwn(value.results, unit)).length
  if (others > 0) text += `. ${found(others, ' more')}`
  return { text, ended: true }
}
