import { describe, expect, it, vi } from 'vitest'
import { linkify, merge, senderLabel, syncRoom } from './room'
import type { RoomMessage } from '../types'

const msg = (id: number, over: Partial<RoomMessage> = {}): RoomMessage => ({
  id, created_at: '2026-10-17T10:00:00+00:00',
  sender: { id: 's', name: 'Ana', kind: 'tester' }, mine: false, body: `m${id}`,
  audio: false, duration_ms: null, secret: false, deleted: false, ...over,
})

describe('merge', () => {
  it('keeps ids ascending and replaces a message by id', () => {
    const out = merge([msg(1), msg(3)], [msg(2), msg(3, { deleted: true, body: null })])
    expect(out.map(m => m.id)).toEqual([1, 2, 3])
    expect(out[2].deleted).toBe(true)
  })
  it('drops everything at or below cleared_through', () => {
    expect(merge([msg(1), msg(2)], [msg(3)], 2).map(m => m.id)).toEqual([3])
  })
})

describe('syncRoom', () => {
  it('pages forward when the newest page does not reach the cache', async () => {
    const fetchPage = vi.fn(async (after: number) => {
      if (after === 0) return { messages: [msg(300)], unread: 0, cleared_through: 0 }
      return { messages: [msg(201)], unread: 0, cleared_through: 0 }
    })
    const out = await syncRoom([msg(200)], fetchPage)
    expect(fetchPage).toHaveBeenCalledWith(0)
    expect(fetchPage).toHaveBeenCalledWith(200)
    expect(out.map(m => m.id)).toEqual([200, 201, 300])
  })
  it('applies cleared_through to the cache', async () => {
    const out = await syncRoom([msg(1), msg(2)], async () => ({ messages: [msg(5)], unread: 0, cleared_through: 2 }))
    expect(out.map(m => m.id)).toEqual([5])
  })
})

describe('senderLabel', () => {
  it('names the sender by who is looking', () => {
    expect(senderLabel(msg(1, { mine: true }), true)).toBe('You')
    expect(senderLabel(msg(1, { sender: { id: 'o', name: 'x', kind: 'owner' } }), true)).toBe('Owner')
    expect(senderLabel(msg(1, { sender: { id: 'o', name: 'x', kind: 'owner' } }), false)).toBe('x')
    expect(senderLabel(msg(1), true)).toBe('Ana')
  })
})

describe('linkify', () => {
  it('links only http and https, without trailing punctuation', () => {
    const parts = linkify('see https://a.test/x. and javascript:alert(1) or http://b.test')
    expect(parts.filter(p => p.href).map(p => p.href)).toEqual(['https://a.test/x', 'http://b.test'])
    expect(parts.map(p => p.text).join('')).toBe('see https://a.test/x. and javascript:alert(1) or http://b.test')
  })
})
