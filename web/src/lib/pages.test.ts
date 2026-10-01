import { describe, expect, it } from 'vitest'
import { displayOrder, groupByPage, nextAfterVerdict, noteLabel, pageKey } from './pages'
import type { Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

const preview = (id: number, over: Partial<Task> = {}) => mk(id, {
  path: '(hosted preview)',
  previews: [{ id: id * 10, task_id: id, version: 1, created_at: '' }],
  ...over,
})

describe('groupByPage', () => {
  it('groups by exact path, in first-seen order, keeping task order', () => {
    const groups = groupByPage([
      mk(1, { path: '/cart', feature: 'a' }),
      mk(2, { path: '/checkout' }),
      mk(3, { path: '/cart', feature: 'b' }),
      mk(4, { path: '/cart?step=2' }),
    ])
    expect(groups.map(g => g.label)).toEqual(['/cart', '/checkout', '/cart?step=2'])
    expect(groups[0].tasks.map(t => t.id)).toEqual([1, 3])
    expect(groups.every(g => !g.preview)).toBe(true)
  })

  it('gives every preview its own group, labelled by title', () => {
    const groups = groupByPage([
      preview(1, { title: 'Banner' }),
      preview(2, { title: 'Footer' }),
    ])
    expect(groups.map(g => g.label)).toEqual(['Banner', 'Footer'])
    expect(groups.map(g => g.preview)).toEqual([true, true])
    expect(pageKey(groups[0].tasks[0])).not.toBe(pageKey(groups[1].tasks[0]))
  })
})

describe('displayOrder', () => {
  it('walks zones in queue order, page by page', () => {
    const order = displayOrder([
      mk(1, { path: '/a' }),
      mk(2, { path: '/b', status: 'failed', note: 'x' }),
      mk(3, { path: '/b' }),
      mk(4, { path: '/a' }),
      mk(5, { path: '/c', status: 'screened' }),
    ])
    expect(order).toEqual([1, 4, 3, 5, 2])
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
  // Server order interleaves pages; the human is working through /cart.
  const after = [
    mk(1, { path: '/cart', status: 'passed' }),
    mk(2, { path: '/checkout' }),
    mk(3, { path: '/cart' }),
  ]

  it('stays on the page that was just verdicted while it has pending checks', () => {
    expect(nextAfterVerdict(after, 1)).toBe(3)
  })

  it('moves to the first pending check in display order once the page is done', () => {
    const done = [...after.slice(0, 2), mk(3, { path: '/cart', status: 'failed', note: 'x' })]
    expect(nextAfterVerdict(done, 1)).toBe(2)
  })

  it('falls back to display order when nothing was selected', () => {
    expect(nextAfterVerdict(after, null)).toBe(2)
    expect(nextAfterVerdict([mk(1, { status: 'passed' })], 1)).toBeNull()
  })
})
