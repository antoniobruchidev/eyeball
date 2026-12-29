import { describe, expect, it } from 'vitest'
import type { TerminalHandoff, TerminalSession } from '../types'
import { finishedMarker, newHandoffTabs, tabBadge, tabLabel, visibleTabs } from './terminalTabs'

function session(over: Partial<TerminalSession> & { id: string }): TerminalSession {
  return {
    created_at: '2026-10-21T10:00:00Z', exited: false, exit_status: null, clients: 0,
    kept: false, handoff: null, ...over,
  }
}
function handoff(over: Partial<TerminalHandoff> = {}): TerminalHandoff {
  return {
    id: 'h_1', command: 'eas login', reason: 'needs a login', state: 'waiting',
    outcome: null, exit_status: null, ...over,
  }
}

describe('visibleTabs', () => {
  it('keeps a kept exited tab and drops a plain exited one', () => {
    const live = session({ id: 'live00', created_at: '2026-10-21T10:00:00Z' })
    const kept = session({ id: 'kept00', created_at: '2026-10-21T10:01:00Z', exited: true, kept: true })
    const plain = session({ id: 'plain0', created_at: '2026-10-21T10:02:00Z', exited: true })
    expect(visibleTabs([plain, kept, live]).map(s => s.id)).toEqual(['live00', 'kept00'])
  })
})

describe('tabLabel', () => {
  it('shows the short id for a plain tab', () => {
    expect(tabLabel(session({ id: 'abcdef123456' }))).toBe('abcdef')
  })
  it('shows the name a tab was given, such as that of a moved chat', () => {
    expect(tabLabel(session({ id: 'abcdef123456', label: 'Claude' }))).toBe('Claude')
  })
  it('shows a handoff command, cut with an ellipsis when long', () => {
    expect(tabLabel(session({ id: 'x', handoff: handoff() }))).toBe('eas login')
    const long = tabLabel(session({ id: 'x', handoff: handoff({ command: 'git rebase -i origin/main --autosquash' }) }))
    expect(long).toHaveLength(24)
    expect(long.endsWith('…')).toBe(true)
  })
})

describe('tabBadge', () => {
  const finished = (over: Partial<TerminalHandoff>) =>
    session({ id: 'x', exited: true, kept: true, handoff: handoff({ state: 'finished', ...over }) })
  it('is null for a plain tab', () => expect(tabBadge(session({ id: 'x' }))).toBeNull())
  it('follows the handoff state and outcome', () => {
    expect(tabBadge(session({ id: 'x', handoff: handoff() }))).toBe('waiting')
    expect(tabBadge(session({ id: 'x', handoff: handoff({ state: 'running' }) }))).toBe('running')
    expect(tabBadge(finished({ outcome: 'exit', exit_status: 0 }))).toBe('ok')
    expect(tabBadge(finished({ outcome: 'exit', exit_status: 1 }))).toBe('failed')
    expect(tabBadge(finished({ outcome: 'cancelled' }))).toBe('cancelled')
    expect(tabBadge(finished({ outcome: 'closed' }))).toBe('closed')
  })
})

describe('finishedMarker', () => {
  it('words each outcome', () => {
    const done = (over: Partial<TerminalHandoff>) =>
      session({ id: 'x', exited: true, handoff: handoff({ state: 'finished', ...over }) })
    expect(finishedMarker(done({ outcome: 'exit', exit_status: 2 }))).toBe('[finished: exit 2]')
    expect(finishedMarker(done({ outcome: 'cancelled' }))).toBe('[cancelled]')
    expect(finishedMarker(done({ outcome: 'closed' }))).toBe('[closed]')
  })
})

describe('newHandoffTabs', () => {
  it('returns only handoff tabs that were not there before', () => {
    const old = session({ id: 'old', handoff: handoff() })
    const plain = session({ id: 'plain' })
    const fresh = session({ id: 'fresh', handoff: handoff({ id: 'h_2' }) })
    expect(newHandoffTabs([old], [old, plain, fresh]).map(s => s.id)).toEqual(['fresh'])
    expect(newHandoffTabs([old, fresh], [old, fresh])).toEqual([])
  })
})
