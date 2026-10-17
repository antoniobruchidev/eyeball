import { describe, expect, it } from 'vitest'
import { newReturns, relativeTime, waiting } from './devices'
import type { Device, DeviceReturn } from '../types'

const dev = (id: string, state: Device['state']): Device => ({
  id, name: id, kind: 'tester', state, user_agent: '', first_ip: '1.1.1.1',
  last_ip: '1.1.1.1', created_at: '2026-10-17T10:00:00+00:00', last_seen: '2026-10-17T10:00:00+00:00',
})
const ret = (device_id: string, at: number): DeviceReturn => ({ device_id, name: device_id, kind: 'tester', at })

describe('waiting', () => {
  it('keeps only the pending devices', () => {
    expect(waiting([dev('a', 'allowed'), dev('b', 'pending'), dev('c', 'denied')]).map(d => d.id))
      .toEqual(['b'])
  })
})

describe('newReturns', () => {
  it('reports only returns that were not in the previous list', () => {
    const prev = [ret('a', 100)]
    expect(newReturns(prev, [ret('a', 100), ret('b', 200)])).toEqual([ret('b', 200)])
  })
  it('counts the same device returning again as new', () => {
    expect(newReturns([ret('a', 100)], [ret('a', 100), ret('a', 900)])).toEqual([ret('a', 900)])
  })
  it('reports nothing when nothing changed', () => {
    expect(newReturns([ret('a', 100)], [ret('a', 100)])).toEqual([])
  })
})

describe('relativeTime', () => {
  const now = Date.parse('2026-10-17T10:10:00+00:00')
  it('reads an ISO stamp in plain words', () => {
    expect(relativeTime('2026-10-17T10:09:40+00:00', now)).toBe('just now')
    expect(relativeTime('2026-10-17T10:05:00+00:00', now)).toBe('5 minutes ago')
    expect(relativeTime('2026-10-17T10:09:00+00:00', now)).toBe('1 minute ago')
    expect(relativeTime('2026-10-17T07:10:00+00:00', now)).toBe('3 hours ago')
    expect(relativeTime('2026-10-15T10:10:00+00:00', now)).toBe('2 days ago')
  })
  it('says never for an unreadable stamp', () => {
    expect(relativeTime('', now)).toBe('never')
  })
})
