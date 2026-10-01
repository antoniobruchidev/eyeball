import { describe, expect, it } from 'vitest'
import { dockBadges, docSrc, frameSrc, groupByFeature, hasPreview, latestVersion, nextSelection, partition, search } from './queue'
import type { Config, Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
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

  it('partition buckets screened separately', () => {
    const tasks = [
      { id: 1, status: 'pending' },
      { id: 2, status: 'screened' },
      { id: 3, status: 'passed' },
    ] as Task[]
    const zones = partition(tasks)
    expect(zones.screened.map(t => t.id)).toEqual([2])
    expect(zones.pending.map(t => t.id)).toEqual([1])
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

describe('nextSelection', () => {
  // The list the server returns after a pass: the cleared task is still in
  // it, sorted to the head of the passed block.
  const afterPass = [
    mk(1, { status: 'passed' }), mk(2), mk(3),
  ]

  it('advances past the task just cleared, even though it is still listed', () => {
    expect(nextSelection(afterPass, 1, true)).toBe(2)
  })

  it('holds a deliberately opened passed task when not advancing', () => {
    expect(nextSelection(afterPass, 1, false)).toBe(1)
  })

  it('falls forward when the selected task has left the list', () => {
    expect(nextSelection(afterPass, 99, false)).toBe(2)
  })

  it('selects nothing when no task is pending', () => {
    expect(nextSelection([mk(1, { status: 'failed' })], null, true)).toBe(null)
    expect(nextSelection([], 1, true)).toBe(null)
  })

  it('gives the same answer when React invokes it twice (StrictMode)', () => {
    // The updater must be pure: a second invocation with the same arguments
    // cannot see a flag the first one consumed.
    expect(nextSelection(afterPass, 1, true)).toBe(nextSelection(afterPass, 1, true))
    expect(nextSelection(afterPass, 1, false)).toBe(nextSelection(afterPass, 1, false))
  })
})

const cfg: Config = { base_url: 'http://localhost:3000', port: 7317, preview_port: 7318, terminal: false }

const withPreviews = (id: number, versions: number[]): Task => ({
  ...mk(id),
  path: '(hosted preview)',
  previews: versions.map(v => ({
    id: id * 100 + v, task_id: id, version: v, created_at: '',
  })),
})

describe('frameSrc', () => {
  it('joins base_url and path for a normal task', () => {
    expect(frameSrc({ ...mk(1), path: '/cart' }, cfg, 'localhost')).toBe('http://localhost:3000/cart')
  })

  it('strips a trailing slash from base_url', () => {
    const slashed = { ...cfg, base_url: 'http://localhost:3000/' }
    expect(frameSrc({ ...mk(1), path: '/cart' }, slashed, 'localhost'))
      .toBe('http://localhost:3000/cart')
  })

  it('points a preview task at the preview port, latest version', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, 'localhost'))
      .toBe('http://localhost:7318/p/4/2')
  })

  it('honours an explicitly selected version', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, 'localhost', 1))
      .toBe('http://localhost:7318/p/4/1')
  })

  it('ignores base_url entirely for a preview task', () => {
    const odd = { ...cfg, base_url: 'http://example.test' }
    expect(frameSrc(withPreviews(4, [1]), odd, 'localhost')).toContain('localhost:7318')
  })

  it('uses 127.0.0.1 hostname when provided', () => {
    expect(frameSrc(withPreviews(4, [2]), cfg, '127.0.0.1'))
      .toBe('http://127.0.0.1:7318/p/4/2')
  })

  it('respects hostname parameter over default localhost', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, '192.168.1.1'))
      .toBe('http://192.168.1.1:7318/p/4/2')
  })

  it('uses hostname with explicit version selection', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, '127.0.0.1', 1))
      .toBe('http://127.0.0.1:7318/p/4/1')
  })

  it('keeps using base_url hostname for normal tasks regardless of hostname parameter', () => {
    expect(frameSrc({ ...mk(1), path: '/cart' }, cfg, '127.0.0.1'))
      .toBe('http://localhost:3000/cart')
  })
})

describe('docSrc', () => {
  it('points at the preview origin by explicit hostname', () => {
    const config = { base_url: 'http://x', port: 7317, preview_port: 7318, terminal: false }
    expect(docSrc(config, '127.0.0.1', 'abc123'))
      .toBe('http://127.0.0.1:7318/doc/abc123')
  })
})

describe('hasPreview / latestVersion', () => {
  it('detects a preview task', () => {
    expect(hasPreview(withPreviews(4, [1]))).toBe(true)
    expect(hasPreview(mk(1))).toBe(false)
  })

  it('reports the highest version, not the last in the array', () => {
    const shuffled = withPreviews(4, [2, 3, 1])
    expect(latestVersion(shuffled)).toBe(3)
  })

  it('reports null when there are no previews', () => {
    expect(latestVersion(mk(1))).toBeNull()
  })
})

describe('dockBadges', () => {
  it('counts only pending tasks, and pending previews separately', () => {
    const tasks = [
      withPreviews(1, [1]),
      mk(2),
      { ...withPreviews(3, [1]), status: 'failed' as const },
      { ...withPreviews(4, [1]), status: 'passed' as const },
    ]
    expect(dockBadges(tasks)).toEqual({ queue: 2, preview: 1 })
  })

  it('is zero for an empty queue', () => {
    expect(dockBadges([])).toEqual({ queue: 0, preview: 0 })
  })
})
