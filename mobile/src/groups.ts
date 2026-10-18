// Mirrors web/src/lib/groups.ts (mobile does not import web code) — keep the two in step.
import type { Task } from './types'


/** A task is a preview, not a route, once it has hosted preview versions. */
function hasPreview(task: Task): boolean {
  return (task.previews?.length ?? 0) > 0
}

/** Split by status, preserving the server's ordering. Archived is dropped. */
function partition(tasks: Task[]) {
  return {
    failed: tasks.filter(t => t.status === 'failed'),
    pending: tasks.filter(t => t.status === 'pending'),
    screened: tasks.filter(t => t.status === 'screened'),
    passed: tasks.filter(t => t.status === 'passed'),
  }
}

/** What the repo declared: tiers lowest first, then roles or duties (never both). */
export interface Declaration {
  tiers: string[]
  roles: string[]
  duties: Record<string, string | null>
}

export interface WhoGroup { key: string; label: string; tasks: Task[] }
export interface TierGroup { key: string; label: string; groups: WhoGroup[] }
export interface RouteChip { key: string; label: string; pending: number }

const ANY_TIER = 'Any tier'
const UNDECLARED = ' (undeclared)'

function dutiesLabel(duties: string[]): string {
  return `employee with ${duties.join(' + ')} duties`
}

/** The label for a task's who, without a declaration to judge it against. */
export function whoLabel(task: Task): string {
  if (task.duties && task.duties.length) return dutiesLabel(task.duties)
  if (task.role) return task.role
  return 'Anyone'
}

/** Zone order inside a group: pending, screened, failed, passed. */
function zoned(tasks: Task[]): Task[] {
  const z = partition(tasks)
  return [...z.pending, ...z.screened, ...z.failed, ...z.passed]
}

interface Ranked { rank: number; order: number; label: string; key: string }

function whoOf(task: Task, decl: Declaration): Ranked {
  const dutyNames = Object.keys(decl.duties)
  const dutiesKind = dutyNames.length > 0
  const rolesKind = decl.roles.length > 0
  const duties = task.duties && task.duties.length ? task.duties : null

  if (duties) {
    const ok = dutiesKind && duties.every(d => d in decl.duties)
    const label = dutiesLabel(duties) + (ok ? '' : UNDECLARED)
    return { rank: ok ? 1 : 2, order: duties.length, label, key: duties.join('+') }
  }
  if (task.role) {
    const i = rolesKind ? decl.roles.indexOf(task.role) : -1
    if (i >= 0) return { rank: 0, order: i, label: task.role, key: task.role }
    return { rank: 2, order: 0, label: task.role + UNDECLARED, key: task.role }
  }
  // Nothing to tell "anyone" apart from, so the heading would only repeat itself.
  const label = dutiesKind ? 'Anyone in the workplace' : rolesKind ? 'Anyone' : ''
  // Duties repos put Anyone first; roles repos list it after the declared roles.
  return { rank: rolesKind ? 1 : 0, order: rolesKind ? Number.MAX_SAFE_INTEGER : 0, label, key: '*' }
}

function compareWho(a: Ranked, b: Ranked): number {
  return a.rank - b.rank || a.order - b.order || a.label.localeCompare(b.label)
}

/** Tier, then who, then the checks in zone order. Archived checks are dropped. */
export function groupQueue(tasks: Task[], decl: Declaration): TierGroup[] {
  const live = tasks.filter(t => t.status !== 'archived')
  let tiers = decl.tiers
  if (!tiers.length && live.some(t => t.tier === 'paid')) tiers = ['free', 'paid']

  const bare =
    !tiers.length && !decl.roles.length && !Object.keys(decl.duties).length &&
    live.every(t => !t.tier && !t.role && !(t.duties && t.duties.length))
  if (bare) {
    if (!live.length) return []
    return [{ key: 'tier:*', label: '', groups: [{ key: 'who:tier:*|*', label: '', tasks: zoned(live) }] }]
  }

  const tierOf = (t: Task): { rank: number; order: number; label: string; key: string } => {
    if (!t.tier) return { rank: 0, order: 0, label: ANY_TIER, key: 'tier:*' }
    const i = tiers.indexOf(t.tier)
    if (i >= 0) return { rank: 1, order: i, label: t.tier, key: `tier:${t.tier}` }
    return { rank: 2, order: 0, label: t.tier + UNDECLARED, key: `tier:${t.tier}` }
  }

  const byTier = new Map<string, { t: ReturnType<typeof tierOf>; tasks: Task[] }>()
  for (const task of live) {
    const t = tierOf(task)
    const slot = byTier.get(t.key) ?? { t, tasks: [] }
    slot.tasks.push(task)
    byTier.set(t.key, slot)
  }

  return [...byTier.values()]
    .sort((a, b) => a.t.rank - b.t.rank || a.t.order - b.t.order || a.t.label.localeCompare(b.t.label))
    .map(({ t, tasks: inTier }) => {
      const byWho = new Map<string, { w: Ranked; tasks: Task[] }>()
      for (const task of inTier) {
        const w = whoOf(task, decl)
        const key = `who:${t.key}|${w.key}`
        const slot = byWho.get(key) ?? { w: { ...w, key }, tasks: [] }
        slot.tasks.push(task)
        byWho.set(key, slot)
      }
      const groups = [...byWho.values()]
        .sort((a, b) => compareWho(a.w, b.w))
        .map(({ w, tasks: ts }) => ({ key: w.key, label: w.label, tasks: zoned(ts) }))
      return { key: t.key, label: t.label, groups }
    })
}

/** One chip per route, plus one shared `Previews` chip; counts pending checks. */
export function routeChips(tasks: Task[]): RouteChip[] {
  const chips = new Map<string, RouteChip>()
  let preview: RouteChip | null = null
  for (const task of tasks) {
    if (task.status === 'archived') continue
    let chip: RouteChip
    if (hasPreview(task)) {
      preview = preview ?? { key: 'preview', label: 'Previews', pending: 0 }
      chip = preview
    } else {
      const key = `path:${task.path}`
      chip = chips.get(key) ?? { key, label: task.path, pending: 0 }
      chips.set(key, chip)
    }
    if (task.status === 'pending') chip.pending += 1
  }
  const paths = [...chips.values()].sort((a, b) => a.label.localeCompare(b.label))
  return preview ? [...paths, preview] : paths
}

/** Checks on any of the chosen routes; an empty set is no filter. */
export function byRoutes(tasks: Task[], on: Set<string>): Task[] {
  if (!on.size) return tasks
  return tasks.filter(t => on.has(hasPreview(t) ? 'preview' : `path:${t.path}`))
}
