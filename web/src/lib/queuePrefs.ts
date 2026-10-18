import { routeChips } from './groups'
import type { Task } from '../types'

const COLLAPSED = 'eyeball.collapsed'
const ROUTES = 'eyeball.routes'

function loadList(key: string): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : []
  } catch {
    return []
  }
}

function saveList(key: string, values: Set<string>): void {
  try {
    if (values.size) localStorage.setItem(key, JSON.stringify([...values]))
    else localStorage.removeItem(key)
  } catch {
    // Private mode or blocked storage: the choice just isn't remembered.
  }
}

/** Who-group keys the human folded away. */
export const loadCollapsed = () => new Set(loadList(COLLAPSED))
export const saveCollapsed = (keys: Set<string>) => saveList(COLLAPSED, keys)

/** Route chip keys that are on; empty means All. */
export const loadRoutes = () => new Set(loadList(ROUTES))
export const saveRoutes = (keys: Set<string>) => saveList(ROUTES, keys)

/** The saved chips that still exist: a route nobody files against any more
 * must not hide the whole queue behind a chip that is not on screen. */
export function activeRoutes(tasks: Task[], saved: Set<string>): Set<string> {
  if (!saved.size) return saved
  const live = new Set(routeChips(tasks).map(c => c.key))
  return new Set([...saved].filter(k => live.has(k)))
}
