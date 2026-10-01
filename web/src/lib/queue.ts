import type { Config, Task } from '../types'

export interface FeatureGroup {
  feature: string | null
  tasks: Task[]
}

/** Split by status, preserving the server's ordering. Archived is dropped. */
export function partition(tasks: Task[]) {
  return {
    failed: tasks.filter(t => t.status === 'failed'),
    pending: tasks.filter(t => t.status === 'pending'),
    screened: tasks.filter(t => t.status === 'screened'),
    passed: tasks.filter(t => t.status === 'passed'),
  }
}

/** Group by feature, first-appearance order, unlabelled tasks last. */
export function groupByFeature(tasks: Task[]): FeatureGroup[] {
  const named = new Map<string, Task[]>()
  const unlabelled: Task[] = []

  for (const task of tasks) {
    if (task.feature) {
      const bucket = named.get(task.feature)
      if (bucket) bucket.push(task)
      else named.set(task.feature, [task])
    } else {
      unlabelled.push(task)
    }
  }

  const groups: FeatureGroup[] = [...named].map(([feature, ts]) => ({
    feature, tasks: ts,
  }))
  if (unlabelled.length) groups.push({ feature: null, tasks: unlabelled })
  return groups
}

/** Filter for the Verified zone: the archive that grows without bound.
 *
 * Every whitespace-separated term must appear in the title or the path,
 * case-insensitively, so "cart badge" finds a task titled "Badge" at
 * /cart without caring about order. */
export function search(tasks: Task[], query: string): Task[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (!terms.length) return tasks
  return tasks.filter(task => {
    const haystack = `${task.title} ${task.path}`.toLowerCase()
    return terms.every(term => haystack.includes(term))
  })
}

/** Which task the dashboard should have selected after a refresh.
 *
 * Pure on purpose: React may run a state updater more than once for one
 * update, so the caller reads and clears its "advance" flag before calling
 * this, and the same arguments must always give the same answer.
 *
 * `advance` is set by a verdict or an archive — that task is done with, so
 * the queue moves on. Every other refresh holds the selection where it is,
 * including on a passed task opened deliberately from the Verified zone,
 * and only falls forward when the selected task has left the list. */
export function nextSelection(
  tasks: Task[],
  current: number | null,
  advance: boolean,
): number | null {
  const nextPending = tasks.find(t => t.status === 'pending')?.id ?? null
  if (advance) return nextPending
  if (current != null && tasks.some(t => t.id === current)) return current
  return nextPending
}

/** Check if a task has any preview versions. */
export function hasPreview(task: Task): boolean {
  return task.previews.length > 0
}

/** Counts for the dock chips. Pending only: a failed task is waiting on the
 * agent, not on the human, so it is not on their to-do. */
export function dockBadges(tasks: Task[]): { queue: number; preview: number } {
  const pending = tasks.filter(t => t.status === 'pending')
  return { queue: pending.length, preview: pending.filter(hasPreview).length }
}

/** Get the highest version number from a task's previews, or null if none. */
export function latestVersion(task: Task): number | null {
  if (!task.previews.length) return null
  return task.previews.reduce((max, p) => (p.version > max ? p.version : max), 0)
}

/** Where the preview pane should point for this task.
 *
 * `hostname` is required on purpose: the companion server binds to
 * 127.0.0.1 by default, but "localhost" can resolve to ::1, giving a
 * healthy server, a well-formed URL, and a blank iframe with nothing in
 * any log. A default that silently reintroduces that mismatch would be
 * the wrong default, so callers must say which host they mean — in
 * practice, `window.location.hostname`, so the frame shares the parent
 * page's hostname by construction. */
export function frameSrc(
  task: Task,
  config: Config,
  hostname: string,
  version?: number | null,
): string {
  if (hasPreview(task)) {
    const v = version ?? latestVersion(task)
    return `http://${hostname}:${config.preview_port}/p/${task.id}/${v}`
  }
  return config.base_url.replace(/\/$/, '') + task.path
}

/** The preview-origin URL for a rendered doc. `hostname` is explicit for
 * the same ::1-vs-127.0.0.1 reason `frameSrc` documents above. */
export function docSrc(config: Config, hostname: string, id: string): string {
  return `http://${hostname}:${config.preview_port}/doc/${id}`
}
