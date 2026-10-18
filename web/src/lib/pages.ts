/**
 * The order j/k walk and where a verdict sends the selection: the queue as
 * `groupQueue` shows it (tier, then who, then zones).
 */
import { groupQueue } from './groups'
import type { Declaration } from './groups'
import type { Task } from '../types'

/** The order j/k walk: tier, then who-group, then zones. */
export function displayOrder(tasks: Task[], decl: Declaration): number[] {
  return groupQueue(tasks, decl)
    .flatMap(tier => tier.groups.flatMap(group => group.tasks.map(t => t.id)))
}

/** Where a verdict or an archive sends the selection. The next pending
 * check in the who-group just verdicted comes first, so a group is worked
 * through to the end; then the first pending check in display order. */
export function nextAfterVerdict(
  tasks: Task[], doneId: number | null, decl: Declaration,
): number | null {
  const groups = groupQueue(tasks, decl).flatMap(tier => tier.groups)
  const pendingIn = (ts: Task[]) => ts.find(t => t.status === 'pending')
  const home = doneId === null ? undefined : groups.find(g => g.tasks.some(t => t.id === doneId))
  const next = (home && pendingIn(home.tasks))
    ?? groups.map(g => pendingIn(g.tasks)).find(t => t !== undefined)
  return next?.id ?? null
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
