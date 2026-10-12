import type { Counts, Task } from '../types'

/** A chip in the role picker. `undeclared`: a role no longer in config that
 * open tasks still carry — shown so those tasks never become unreachable. */
export interface PickerRole { name: string; undeclared: boolean }

export function pickerRoles(declared: string[], tasks: Task[]): PickerRole[] {
  const out = declared.map(name => ({ name, undeclared: false }))
  const known = new Set(declared)
  for (const t of tasks) {
    if (t.role && t.status !== 'archived' && !known.has(t.role)) {
      known.add(t.role)
      out.push({ name: t.role, undeclared: true })
    }
  }
  return out
}

/** The tasks a pick shows: null is All; a role shows its own checks plus the
 * role-less ones, which hold for every role. */
export function visible(tasks: Task[], pick: string | null): Task[] {
  if (pick === null) return tasks
  return tasks.filter(t => t.role === pick || t.role == null)
}

export function pendingCount(tasks: Task[], pick: string | null): number {
  return visible(tasks, pick).filter(t => t.status === 'pending').length
}

/** Zone counts for a filtered list. Archived tasks are never listed, so that
 * one count stays the server's. */
export function countsOf(tasks: Task[], base: Counts): Counts {
  const out: Counts = { ...base, pending: 0, passed: 0, failed: 0, screened: 0 }
  for (const t of tasks) if (t.status !== 'archived') out[t.status] += 1
  return out
}

/** A saved pick the picker no longer offers falls back to All rather than
 * leaving an empty queue behind a chip that is not there. */
export function resolvePick(saved: string | null, roles: PickerRole[]): string | null {
  return saved !== null && roles.some(r => r.name === saved) ? saved : null
}

/** The selection after the view changed under it: kept while still shown,
 * otherwise the first pending check, otherwise the first check, otherwise none. */
export function keepOrFirst(view: Task[], current: number | null): number | null {
  if (current !== null && view.some(t => t.id === current)) return current
  return view.find(t => t.status === 'pending')?.id ?? view[0]?.id ?? null
}

const KEY = 'eyeball.rolePick'

export function loadPick(): string | null {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}

export function savePick(pick: string | null): void {
  try {
    if (pick === null) localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, pick)
  } catch {
    // Private mode or blocked storage: the pick just isn't remembered.
  }
}

export function parseRoles(text: string): string[] {
  return text.split(',').map(s => s.trim()).filter(Boolean)
}

export type Tier = 'free' | 'paid'

/** null is All. Free is everything not marked paid — including tasks from
 * a server too old to send the flag. */
export function byTier(tasks: Task[], tier: Tier | null): Task[] {
  if (tier === null) return tasks
  return tasks.filter(t => (t.paid === true) === (tier === 'paid'))
}

export function hasPaid(tasks: Task[]): boolean {
  return tasks.some(t => t.paid === true)
}

/** The tier filter exists only once something is paid; until then a saved
 * pick must not hide the queue behind a filter that is not on screen. */
export function resolveTier(saved: Tier | null, tasks: Task[]): Tier | null {
  return hasPaid(tasks) ? saved : null
}

const TIER_KEY = 'eyeball.tierPick'

export function loadTier(): Tier | null {
  try {
    const value = localStorage.getItem(TIER_KEY)
    return value === 'free' || value === 'paid' ? value : null
  } catch {
    return null
  }
}

export function saveTier(tier: Tier | null): void {
  try {
    if (tier === null) localStorage.removeItem(TIER_KEY)
    else localStorage.setItem(TIER_KEY, tier)
  } catch {
    // Not remembered; the filter still works for this visit.
  }
}
