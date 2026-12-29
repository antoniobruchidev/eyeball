import { describe, expect, it } from 'vitest'
import type { ChatItem, ChatState } from './chatApi'
import { added, NO_DRAFT, settled } from './chatDraft'

const lost = { id: 'm_1', text: 'waited' }
const queue = (...ids: string[]) => ({ queue: ids.map(id => ({ id, text: id, held: false })) }) as ChatState
const sent = (id: string): ChatItem => ({ id, t: 'user', text: 'waited', from: 'owner' })

describe('a draft', () => {
  it('gets more text behind a blank line, and loses nothing', () => {
    expect(added(NO_DRAFT, 'a').text).toBe('a')
    expect(added({ text: 'draft', asked: [], cards: {} }, 'a').text).toBe('draft\n\na')
  })

  it('gets a message whose taking back had no answer, once it no longer waits', () => {
    const draft = { text: 'draft', asked: [lost], cards: {} }
    expect(settled(draft, { state: queue('m_1'), items: [], earlier: false })).toBe(draft)
    expect(settled(draft, { state: null, items: [], earlier: false })).toBe(draft)
    const after = settled(draft, { state: queue(), items: [], earlier: false })
    expect(after).toEqual({ text: 'draft\n\nwaited', asked: [], cards: {} })
    expect(settled(after, { state: queue(), items: [], earlier: false })).toBe(after)
  })

  it('does not get one that was sent after all', () => {
    expect(settled({ text: 'draft', asked: [lost], cards: {} }, { state: queue(), items: [sent('m_1')], earlier: false }))
      .toEqual({ text: 'draft', asked: [], cards: {} })
  })
})
