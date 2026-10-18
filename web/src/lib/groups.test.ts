import { describe, expect, it } from 'vitest'
import type { Status, Task } from '../types'
import { byRoutes, groupQueue, routeChips, whoLabel } from './groups'
import type { Declaration } from './groups'

let n = 0
function task(over: Partial<Task> = {}): Task {
  n += 1
  return {
    id: n, title: `t${n}`, path: '/', what_to_check: '', status: 'pending' as Status,
    note: null, feature: null, priority: 'normal', branch: null, commit_sha: null,
    files: [], created_at: '', updated_at: '', resolved_at: null, previews: [],
    verdict_preview_id: null, screenings: [], tier: null, duties: null, role: null,
    ...over,
  }
}

const none: Declaration = { tiers: [], roles: [], duties: {} }
const gym: Declaration = {
  tiers: ['free', 'extra', 'pro', 'max'],
  roles: [],
  duties: { bookings: 'free', classes: 'free', coaching: 'pro' },
}
const roles: Declaration = { tiers: ['free', 'pro'], roles: ['admin', 'staff'], duties: {} }

describe('groupQueue', () => {
  it('orders Any tier, then declared tiers lowest first', () => {
    const g = groupQueue(
      [task({ tier: 'max' }), task({ tier: 'free' }), task({ tier: null }), task({ tier: 'pro' })],
      gym,
    )
    expect(g.map(x => x.label)).toEqual(['Any tier', 'free', 'pro', 'max'])
    expect(g.map(x => x.key)).toEqual(['tier:*', 'tier:free', 'tier:pro', 'tier:max'])
  })

  it('hides tiers and who-groups with no checks', () => {
    const g = groupQueue([task({ tier: 'pro', role: 'staff' })], roles)
    expect(g).toHaveLength(1)
    expect(g[0].groups.map(w => w.label)).toEqual(['staff'])
  })

  it('labels duty groups by their duties', () => {
    const g = groupQueue(
      [task({ duties: ['bookings', 'classes'] }), task({ duties: null })],
      gym,
    )
    expect(g[0].groups.map(w => w.label)).toEqual([
      'Anyone in the workplace',
      'employee with bookings + classes duties',
    ])
    expect(whoLabel(task({ duties: ['bookings', 'classes'] }))).toBe(
      'employee with bookings + classes duties',
    )
    expect(whoLabel(task({ role: 'admin' }))).toBe('admin')
    expect(whoLabel(task())).toBe('Anyone')
  })

  it('orders duty groups: anyone, then by size, then alphabetically', () => {
    const g = groupQueue(
      [
        task({ duties: ['bookings', 'classes', 'coaching'] }),
        task({ duties: ['coaching'] }),
        task({ duties: ['classes'] }),
        task({ duties: null }),
        task({ duties: ['bookings', 'coaching'] }),
      ],
      gym,
    )
    expect(g[0].groups.map(w => w.label)).toEqual([
      'Anyone in the workplace',
      'employee with classes duties',
      'employee with coaching duties',
      'employee with bookings + coaching duties',
      'employee with bookings + classes + coaching duties',
    ])
  })

  it('undeclared values group after declared ones', () => {
    const g = groupQueue(
      [task({ tier: 'paid' }), task({ tier: 'max' }), task({ tier: 'free', role: 'ghost' })],
      gym,
    )
    expect(g.map(x => x.label)).toEqual(['free', 'max', 'paid (undeclared)'])
    const free = g[0].groups.map(w => w.label)
    expect(free).toEqual(['ghost (undeclared)'])
    const r = groupQueue(
      [task({ role: 'zed' }), task({ role: 'staff' }), task({ role: 'admin' }), task({ role: null })],
      roles,
    )
    expect(r[0].groups.map(w => w.label)).toEqual(['admin', 'staff', 'Anyone', 'zed (undeclared)'])
  })

  it('leaves the who-group headerless when no roles or duties are declared', () => {
    const tiersOnly: Declaration = { tiers: ['free', 'pro'], roles: [], duties: {} }
    const g = groupQueue([task({ tier: 'free' }), task({ tier: 'pro' })], tiersOnly)
    expect(g.map(t => t.label)).toEqual(['free', 'pro'])
    expect(g.map(t => t.groups.map(w => w.label))).toEqual([[''], ['']])
  })

  it('treats paid as a tier when none are declared', () => {
    const g = groupQueue([task({ tier: 'paid' }), task({ tier: 'free' })], none)
    expect(g.map(x => x.label)).toEqual(['free', 'paid'])
  })

  it('keeps zone order inside a group', () => {
    const [a, b, c, d] = [
      task({ status: 'passed' }), task({ status: 'failed' }),
      task({ status: 'screened' }), task({ status: 'pending' }),
    ]
    const g = groupQueue([a, b, c, d], none)
    expect(g[0].groups[0].tasks.map(t => t.status)).toEqual(['pending', 'screened', 'failed', 'passed'])
  })

  it('nothing declared gives one headerless group', () => {
    const g = groupQueue([task(), task()], none)
    expect(g).toHaveLength(1)
    expect(g[0].groups).toHaveLength(1)
    expect(g[0].groups[0].label).toBe('')
    expect(g[0].groups[0].tasks).toHaveLength(2)
  })
})

describe('route chips', () => {
  it('previews share one chip', () => {
    const pv = [{ id: 1, task_id: 1, version: 1, created_at: '' }]
    const chips = routeChips([
      task({ path: '/preview/a', previews: pv }),
      task({ path: '/preview/b', previews: pv }),
      task({ path: '/billing' }),
    ])
    expect(chips.map(c => c.key)).toEqual(['path:/billing', 'preview'])
    expect(chips[1].label).toBe('Previews')
  })

  it('route chips count pending checks', () => {
    const chips = routeChips([
      task({ path: '/billing' }), task({ path: '/billing', status: 'passed' }),
      task({ path: '/cart' }), task({ path: '/cart', status: 'failed' }),
    ])
    expect(chips).toEqual([
      { key: 'path:/billing', label: '/billing', pending: 1 },
      { key: 'path:/cart', label: '/cart', pending: 1 },
    ])
  })

  it('byRoutes ORs the chips; empty set shows all', () => {
    const pv = [{ id: 1, task_id: 1, version: 1, created_at: '' }]
    const a = task({ path: '/a' }), b = task({ path: '/b' })
    const c = task({ path: '/p', previews: pv })
    const all = [a, b, c]
    expect(byRoutes(all, new Set())).toEqual(all)
    expect(byRoutes(all, new Set(['path:/a', 'preview']))).toEqual([a, c])
  })
})
