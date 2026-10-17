import { useState } from 'react'
import * as api from '../lib/api'
import { shareState } from '../lib/sharing'
import type { Task } from '../types'

interface Props {
  /** What the button covers, e.g. `role admin`, `page /cart`, `task #12`. */
  scope: string
  tasks: Task[]
  /** Called after the server changed the sharing; the task list refreshes. */
  onDone: () => void
}

/** Share a set of tasks with the tester token, or take them back. Owner
 * only: the callers do not render it for testers, and the server refuses
 * the route to them regardless. A mixed set shares all of it first. */
export function ShareButton({ scope, tasks, onDone }: Props) {
  const [busy, setBusy] = useState(false)
  if (tasks.length === 0) return null
  const state = shareState(tasks)
  const unshare = state === 'all'
  const label = unshare ? 'Unshare' : 'Share'

  async function click(e: React.MouseEvent) {
    // Sits beside a row that selects or expands on click.
    e.stopPropagation()
    setBusy(true)
    try {
      await api.shareTasks(tasks.map(t => t.id), !unshare)
      onDone()
    } catch {
      // The failure leaves the state unchanged, which the label shows.
    } finally {
      setBusy(false)
    }
  }

  return (
    <span className="share">
      <button className="button button--small" disabled={busy}
        aria-label={`${label} ${scope} with testers`} onClick={click}>
        {label}
      </button>
      {state === 'some' && <span className="share-some">some shared</span>}
    </span>
  )
}
