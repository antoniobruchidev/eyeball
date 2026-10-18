import { describe, expect, it } from 'vitest'
import { displayOrder, nextAfterVerdict, noteLabel } from './pages'
import type { Declaration } from './groups'
import type { Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

const none: Declaration = { tiers: [], roles: [], duties: {} }
const tiered: Declaration = { tiers: ['free', 'pro'], roles: ['admin', 'staff'], duties: {} }

describe('displayOrder', () => {
  it('walks tier, then who, then zones', () => {
    const order = displayOrder([
      mk(1, { tier: 'pro', role: 'admin' }),
      mk(2, { tier: 'free', role: 'staff', status: 'failed', note: 'x' }),
      mk(3, { tier: 'free', role: 'staff' }),
      mk(4, { tier: 'free', role: 'admin' }),
      mk(5, { tier: 'free', role: 'staff', status: 'screened' }),
    ], tiered)
    expect(order).toEqual([4, 3, 5, 2, 1])
  })

  it('with nothing declared is one list in zone order', () => {
    expect(displayOrder([
      mk(1, { status: 'passed' }), mk(2), mk(3, { status: 'failed', note: 'x' }),
    ], none)).toEqual([2, 3, 1])
  })
})

describe('noteLabel', () => {
  it('labels a note by what the status means', () => {
    expect(noteLabel(mk(1, { status: 'failed', note: 'broken' })))
      .toEqual({ label: 'Failed:', text: 'broken' })
    expect(noteLabel(mk(1, { status: 'passed', note: 'tight spacing' })))
      .toEqual({ label: 'Passed — note:', text: 'tight spacing' })
    expect(noteLabel(mk(1, { status: 'pending', note: 'broken\nreopened: fixed' })))
      .toEqual({ label: 'Earlier notes:', text: 'broken\nreopened: fixed' })
    expect(noteLabel(mk(1, { status: 'screened', note: 'x' }))?.label).toBe('Earlier notes:')
  })

  it('shows nothing without a note, or for an archived task', () => {
    expect(noteLabel(mk(1, { status: 'failed', note: null }))).toBeNull()
    expect(noteLabel(mk(1, { status: 'archived', note: 'archived: gone' }))).toBeNull()
  })
})

describe('nextAfterVerdict', () => {
  // Server order interleaves who-groups; the human is working through admin.
  const after = [
    mk(1, { role: 'admin', status: 'passed', path: '/a' }),
    mk(2, { role: 'staff', path: '/a' }),
    mk(3, { role: 'admin', path: '/b' }),
  ]

  it('stays in the who-group just verdicted, across a page change', () => {
    expect(nextAfterVerdict(after, 1, tiered)).toBe(3)
  })

  it('moves to the first pending check in display order once the group is done', () => {
    const done = [...after.slice(0, 2), mk(3, { role: 'admin', status: 'failed', note: 'x', path: '/b' })]
    expect(nextAfterVerdict(done, 1, tiered)).toBe(2)
  })

  it('falls back to display order when nothing was selected', () => {
    expect(nextAfterVerdict(after, null, tiered)).toBe(3)
    expect(nextAfterVerdict([mk(1, { status: 'passed' })], 1, none)).toBeNull()
  })
})
