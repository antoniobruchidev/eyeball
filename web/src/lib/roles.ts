import type { Counts, Task } from '../types'

/** Zone counts for a filtered list. Archived tasks are never listed, so that
 * one count stays the server's. */
export function countsOf(tasks: Task[], base: Counts): Counts {
  const out: Counts = { ...base, pending: 0, passed: 0, failed: 0, screened: 0 }
  for (const t of tasks) if (t.status !== 'archived') out[t.status] += 1
  return out
}

/** The selection after the view changed under it: kept while still shown,
 * otherwise the first pending check, otherwise the first check, otherwise none. */
export function keepOrFirst(view: Task[], current: number | null): number | null {
  if (current !== null && view.some(t => t.id === current)) return current
  return view.find(t => t.status === 'pending')?.id ?? view[0]?.id ?? null
}

export function parseRoles(text: string): string[] {
  return text.split(',').map(s => s.trim()).filter(Boolean)
}
