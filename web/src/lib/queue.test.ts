import { describe, expect, it } from 'vitest'
import { groupByFeature, partition, search } from './queue'
import type { Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, ...over,
})

describe('partition', () => {
  it('splits by status', () => {
    const out = partition([
      mk(1), mk(2, { status: 'failed' }), mk(3, { status: 'passed' }),
    ])
    expect(out.pending.map(t => t.id)).toEqual([1])
    expect(out.failed.map(t => t.id)).toEqual([2])
    expect(out.passed.map(t => t.id)).toEqual([3])
  })

  it('drops archived tasks', () => {
    expect(partition([mk(1, { status: 'archived' })]).pending).toEqual([])
  })

  it('preserves server order', () => {
    const out = partition([mk(9), mk(3), mk(5)])
    expect(out.pending.map(t => t.id)).toEqual([9, 3, 5])
  })
})

describe('groupByFeature', () => {
  it('groups adjacent and non-adjacent tasks under one feature', () => {
    const groups = groupByFeature([
      mk(1, { feature: 'checkout' }),
      mk(2, { feature: 'search' }),
      mk(3, { feature: 'checkout' }),
    ])
    expect(groups.map(g => g.feature)).toEqual(['checkout', 'search'])
    expect(groups[0].tasks.map(t => t.id)).toEqual([1, 3])
  })

  it('puts unlabelled tasks in a null group at the end', () => {
    const groups = groupByFeature([mk(1), mk(2, { feature: 'checkout' })])
    expect(groups.map(g => g.feature)).toEqual(['checkout', null])
  })

  it('returns nothing for an empty list', () => {
    expect(groupByFeature([])).toEqual([])
  })
})

describe('search', () => {
  const cart = mk(1, { title: 'Cart badge updates', path: '/cart' })
  const login = mk(2, { title: 'Error state', path: '/login?next=/cart' })

  it('returns everything for an empty or whitespace query', () => {
    expect(search([cart, login], '').map(t => t.id)).toEqual([1, 2])
    expect(search([cart, login], '   ').map(t => t.id)).toEqual([1, 2])
  })

  it('matches on title, case-insensitively', () => {
    expect(search([cart, login], 'BADGE').map(t => t.id)).toEqual([1])
  })

  it('matches on path', () => {
    expect(search([cart, login], '/login').map(t => t.id)).toEqual([2])
  })

  it('requires every term, across title and path together', () => {
    expect(search([cart, login], 'error /cart').map(t => t.id)).toEqual([2])
    expect(search([cart, login], 'error /checkout')).toEqual([])
  })
})
