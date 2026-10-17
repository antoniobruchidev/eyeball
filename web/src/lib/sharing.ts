import type { Task } from '../types'

export type ShareState = 'all' | 'some' | 'none'

/** How much of a set of tasks the owner has shared with testers. An empty
 * set reads as 'none': there is nothing to unshare. */
export function shareState(tasks: Task[]): ShareState {
  const shared = tasks.filter(t => t.shared === true).length
  if (shared === 0) return 'none'
  return shared === tasks.length ? 'all' : 'some'
}
