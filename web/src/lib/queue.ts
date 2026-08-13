import type { Task } from '../types'

export interface FeatureGroup {
  feature: string | null
  tasks: Task[]
}

/** Split by status, preserving the server's ordering. Archived is dropped. */
export function partition(tasks: Task[]) {
  return {
    failed: tasks.filter(t => t.status === 'failed'),
    pending: tasks.filter(t => t.status === 'pending'),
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
