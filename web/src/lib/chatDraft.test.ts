import { describe, expect, it } from 'vitest'
import type { ChatItem, ChatState } from './chatApi'
import { added, NO_DRAFT, settled, unsentFact, withWords } from './chatDraft'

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

describe('spoken words', () => {
  it.each([
    ['', 0, 0, 'words|'], ['one two', 3, 3, 'one words| two'], ['one two', 4, 4, 'one words| two'],
    ['one two', 7, 7, 'one two words|'], ['one two', 0, 0, 'words| one two'], ['one two', 0, 3, 'words| two'],
    ['one two', 0, 7, 'words|'], ['one\n', 4, 4, 'one\nwords|'], ['one.', 3, 3, 'one words|.'], ['(x)', 1, 2, '(words|)'],
  ])('come into %j at %i to %i', (text, start, end, wanted) => {
    const { text: now, cursor } = withWords(text, 'words', start, end)
    expect(`${now.slice(0, cursor)}|${now.slice(cursor)}`).toBe(wanted)
  })
})

describe('unsentFact', () => {
  it.each([
    [0, false, null], [0, true, 'Your message has not been sent.'], [1, false, '1 message has not been sent.'],
    [2, false, '2 messages have not been sent.'], [2, true, '2 messages and the one you are writing have not been sent.'],
  ])('%i waiting, writing: %s', (waiting, writing, said) => {
    expect(unsentFact(waiting, writing)).toBe(said)
  })
})
