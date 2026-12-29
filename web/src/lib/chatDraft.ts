import type { CardDraft } from './chatQuestion'
import type { ChatViewState } from './chatState'

/** What the owner has written for one chat and not sent. */
export interface Draft {
  text: string
  /** Waiting messages that were asked back, with no answer from the server.
   * It may have let go of them, and then their text is only here. */
  asked: { id: string; text: string }[]
  /** What was put into the cards of questions, by the question's id. */
  cards: Record<string, CardDraft>
}

export const NO_DRAFT: Draft = { text: '', asked: [], cards: {} }

export function added(draft: Draft, text: string): Draft {
  return { ...draft, text: draft.text.trim() ? `${draft.text}\n\n${text}` : text }
}

/** The draft once the chat shows what became of the messages asked back: one
 * that neither waits nor was sent is the owner's again. */
export function settled(draft: Draft, { state, items }: ChatViewState): Draft {
  if (!state) return draft
  const decided = draft.asked.filter(({ id }) => !state.queue.some(message => message.id === id))
  if (decided.length === 0) return draft
  const back = decided.filter(({ id }) => !items.some(item => item.id === id))
  return back.reduce((all, { text }) => added(all, text),
    { ...draft, asked: draft.asked.filter(message => !decided.includes(message)) })
}

/** `text` with spoken `words` at the cursor, in place of a selection, and where the cursor is after them. */
export function withWords(text: string, words: string, start: number, end: number): { text: string; cursor: number } {
  const before = text.slice(0, start)
  const after = text.slice(end)
  const lead = before === '' || /[\s([{]$/.test(before) ? '' : ' '
  const trail = after === '' || /^[\s.,;:!?)\]}]/.test(after) ? '' : ' '
  const spoken = before + lead + words
  return { text: spoken + trail + after, cursor: spoken.length }
}

/** The same for a draft whose field is not there: they come to its end. */
export function withWordsAtEnd(draft: Draft, words: string): Draft {
  return { ...draft, text: withWords(draft.text, words, draft.text.length, draft.text.length).text }
}

/** What to say of messages that would be lost: those that wait, and the one in the field. */
export function unsentFact(waiting: number, writing: boolean): string | null {
  const messages = `${waiting} message${waiting === 1 ? '' : 's'}`
  if (waiting > 0 && writing) return `${messages} and the one you are writing have not been sent.`
  if (waiting > 0) return `${messages} ${waiting === 1 ? 'has' : 'have'} not been sent.`
  return writing ? 'Your message has not been sent.' : null
}
