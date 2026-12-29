import type { TerminalSession } from '../types'

export type TabBadge = 'waiting' | 'running' | 'ok' | 'failed' | 'cancelled' | 'closed'

const LABEL_LIMIT = 24

/** Live tabs plus kept finished ones, in the order they were made. A plain
 * exited session is the server's to forget after a minute; it never gets a
 * tab. (ISO timestamps sort as text; the sort is stable for equal ones.) */
export function visibleTabs(sessions: TerminalSession[]): TerminalSession[] {
  return sessions
    .filter(s => !s.exited || s.kept === true)
    .sort((a, b) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0))
}

export function tabLabel(s: TerminalSession): string {
  if (!s.handoff) return s.label ?? s.id.slice(0, 6)
  // Same cut as the server's wake-up line: the ellipsis counts toward the limit.
  const flat = s.handoff.command.replace(/\s+/g, ' ').trim()
  return flat.length <= LABEL_LIMIT ? flat : flat.slice(0, LABEL_LIMIT - 1) + '…'
}

export function tabBadge(s: TerminalSession): TabBadge | null {
  const h = s.handoff
  if (!h) return null
  if (h.state === 'waiting') return 'waiting'
  if (h.state === 'running') return 'running'
  if (h.outcome === 'cancelled') return 'cancelled'
  if (h.outcome === 'closed') return 'closed'
  return (h.exit_status ?? s.exit_status) === 0 ? 'ok' : 'failed'
}

/** The line printed once under a finished tab's scrollback. */
export function finishedMarker(s: TerminalSession): string {
  const outcome = s.handoff?.outcome
  if (outcome === 'cancelled') return '[cancelled]'
  if (outcome === 'closed') return '[closed]'
  return `[finished: exit ${s.handoff?.exit_status ?? s.exit_status ?? '?'}]`
}

/** Handoff tabs in `after` that `before` did not have, oldest first. */
export function newHandoffTabs(
  before: TerminalSession[], after: TerminalSession[],
): TerminalSession[] {
  const known = new Set(before.map(s => s.id))
  return after.filter(s => s.handoff && !known.has(s.id))
}
