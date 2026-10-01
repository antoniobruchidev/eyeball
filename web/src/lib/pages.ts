/**
 * The queue's page grouping. One row per page the human opens, holding
 * every check filed against it. That replaces grouping by feature, which
 * put one condensed task per row, often covering several pages behind a
 * single Open button.
 */
import { hasPreview, partition } from './queue'
import type { Task } from '../types'

export interface PageGroup {
  key: string
  /** The path for a page; the task's title for a preview. */
  label: string
  preview: boolean
  tasks: Task[]
}

/** Previews share a placeholder path but are unrelated documents, so each
 * is its own page. */
export function pageKey(task: Task): string {
  return hasPreview(task) ? `preview:${task.id}` : `path:${task.path}`
}

export function groupByPage(tasks: Task[]): PageGroup[] {
  const groups = new Map<string, PageGroup>()
  for (const task of tasks) {
    const key = pageKey(task)
    let group = groups.get(key)
    if (!group) {
      const preview = hasPreview(task)
      group = { key, label: preview ? task.title : task.path, preview, tasks: [] }
      groups.set(key, group)
    }
    group.tasks.push(task)
  }
  return [...groups.values()]
}

/** The order j/k walk: zones as the queue shows them, then page by page. */
export function displayOrder(tasks: Task[]): number[] {
  const zones = partition(tasks)
  return [zones.pending, zones.screened, zones.failed, zones.passed]
    .flatMap(zone => groupByPage(zone).flatMap(group => group.tasks.map(t => t.id)))
}

/** Where a verdict or an archive sends the selection. The next pending
 * check on the page just verdicted comes first, so a page is worked through
 * to the end; then the first pending check in display order. Page order
 * alone cannot do this: a page sorts by its first pending task, so passing
 * that task can move the whole page below another one. */
export function nextAfterVerdict(tasks: Task[], doneId: number | null): number | null {
  const byId = new Map(tasks.map(t => [t.id, t]))
  const pending = displayOrder(tasks)
    .map(id => byId.get(id)!)
    .filter(t => t.status === 'pending')
  const done = doneId === null ? undefined : byId.get(doneId)
  const samePage = done && pending.find(t => pageKey(t) === pageKey(done))
  return (samePage ?? pending[0])?.id ?? null
}

export interface NoteLabel { label: string; text: string }

/** `tasks.note` holds the latest event's note, so what it means depends on
 * the status it sits under. */
export function noteLabel(task: Task): NoteLabel | null {
  if (!task.note) return null
  switch (task.status) {
    case 'failed': return { label: 'Failed:', text: task.note }
    case 'passed': return { label: 'Passed — note:', text: task.note }
    case 'pending':
    case 'screened': return { label: 'Earlier notes:', text: task.note }
    default: return null
  }
}
