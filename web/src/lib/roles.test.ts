import { afterEach, describe, expect, it } from 'vitest'
import { nextAfterVerdict } from './pages'
import {
  byTier, countsOf, hasPaid, keepOrFirst, loadPick, loadTier, parseRoles, pendingCount,
  pickerRoles, resolvePick, resolveTier, savePick, saveTier, visible,
} from './roles'
import type { Counts, Task } from '../types'

function task(over: Partial<Task> = {}): Task {
  return {
    id: 1, title: 't', path: '/a', what_to_check: 'w',
    status: 'pending', note: null, feature: null, priority: 'normal',
    branch: null, commit_sha: null, files: [],
    created_at: '', updated_at: '', resolved_at: null,
    previews: [], verdict_preview_id: null, screenings: [], role: null, paid: false,
    ...over,
  }
}

const tasks = [
  task({ id: 1, role: 'admin' }),
  task({ id: 2, role: 'guest' }),
  task({ id: 3, role: null }),
  task({ id: 4, role: 'admin', status: 'failed' }),
  task({ id: 5, role: 'old', status: 'passed' }),
]

describe('pickerRoles', () => {
  it('lists declared roles first, then undeclared ones found on tasks', () => {
    expect(pickerRoles(['guest', 'admin'], tasks)).toEqual([
      { name: 'guest', undeclared: false },
      { name: 'admin', undeclared: false },
      { name: 'old', undeclared: true },
    ])
  })
  it('is empty with no declared roles and no role on any task', () => {
    expect(pickerRoles([], [task()])).toEqual([])
  })
})

describe('visible', () => {
  it('shows everything for All', () => {
    expect(visible(tasks, null)).toHaveLength(5)
  })
  it('shows a role plus the role-less tasks', () => {
    expect(visible(tasks, 'admin').map(t => t.id)).toEqual([1, 3, 4])
  })
  it('treats a task from an older server (no role key) as any role', () => {
    const old = task({ id: 9 })
    delete (old as Partial<Task>).role
    expect(visible([old], 'admin')).toHaveLength(1)
  })
})

it('counts pending tasks per pick', () => {
  expect(pendingCount(tasks, null)).toBe(3)
  expect(pendingCount(tasks, 'guest')).toBe(2)
})

it('recounts zones for a filtered list, keeping archived from the server', () => {
  const base: Counts = { pending: 9, passed: 9, failed: 9, archived: 7, screened: 9 }
  expect(countsOf(visible(tasks, 'admin'), base)).toEqual({
    pending: 2, passed: 0, failed: 1, archived: 7, screened: 0,
  })
})

describe('resolvePick', () => {
  const roles = pickerRoles(['guest', 'admin'], [])
  it('keeps a pick that is still offered', () => {
    expect(resolvePick('admin', roles)).toBe('admin')
  })
  it('falls back to All for a role no longer offered', () => {
    expect(resolvePick('removed', roles)).toBeNull()
  })
})

describe('keepOrFirst', () => {
  const view = visible(tasks, 'guest')
  it('keeps a selection that is still visible', () => {
    expect(keepOrFirst(view, 3)).toBe(3)
  })
  it('moves a hidden selection to the first visible pending task', () => {
    expect(keepOrFirst(view, 1)).toBe(2)
  })
  it('falls back to the first visible task, then to none', () => {
    expect(keepOrFirst([task({ id: 7, status: 'passed' })], 1)).toBe(7)
    expect(keepOrFirst([], 1)).toBeNull()
  })
})

it('advancing after a verdict stays inside the picked role', () => {
  const list = [
    task({ id: 1, role: 'admin', status: 'passed', path: '/a' }),
    task({ id: 2, role: 'guest', path: '/a' }),
    task({ id: 3, role: 'admin', path: '/b' }),
  ]
  expect(nextAfterVerdict(visible(list, 'admin'), 1)).toBe(3)
})

it('parses a comma-separated roles field', () => {
  expect(parseRoles(' guest, customer ,, admin ')).toEqual(['guest', 'customer', 'admin'])
  expect(parseRoles('   ')).toEqual([])
})

describe('remembered pick', () => {
  afterEach(() => localStorage.clear())
  it('round-trips a role and All', () => {
    savePick('admin')
    expect(loadPick()).toBe('admin')
    savePick(null)
    expect(loadPick()).toBeNull()
  })
  it('round-trips a tier and ignores junk', () => {
    saveTier('paid')
    expect(loadTier()).toBe('paid')
    saveTier(null)
    expect(loadTier()).toBeNull()
    localStorage.setItem('eyeball.tierPick', 'gold')
    expect(loadTier()).toBeNull()
  })
})

describe('tier filter', () => {
  const mixed = [
    task({ id: 1, paid: true, role: 'admin' }),
    task({ id: 2, paid: false, role: 'admin' }),
    task({ id: 3, role: 'guest' }),
    task({ id: 4, paid: true, role: null }),
  ]
  it('splits free and paid, counting a missing flag as free', () => {
    const old = task({ id: 5 })
    delete (old as Partial<Task>).paid
    expect(byTier([...mixed, old], 'free').map(t => t.id)).toEqual([2, 3, 5])
    expect(byTier(mixed, 'paid').map(t => t.id)).toEqual([1, 4])
    expect(byTier(mixed, null)).toHaveLength(4)
  })
  it('combines with the role pick', () => {
    expect(byTier(visible(mixed, 'admin'), 'paid').map(t => t.id)).toEqual([1, 4])
  })
  it('is offered only once a task is paid', () => {
    expect(hasPaid(mixed)).toBe(true)
    expect(hasPaid([task({ paid: false })])).toBe(false)
  })
  it('drops a saved tier when nothing is paid, so the queue is never hidden', () => {
    expect(resolveTier('paid', [task({ paid: false })])).toBeNull()
    expect(resolveTier('paid', mixed)).toBe('paid')
  })
})
