import { describe, expect, it } from 'vitest'
import { groupByFeature, partition } from './queue'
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
