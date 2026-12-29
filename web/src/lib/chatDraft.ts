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
