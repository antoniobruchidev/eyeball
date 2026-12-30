import type { SentFile } from './chatApi'
import type { CardDraft } from './chatQuestion'
import type { ChatViewState } from './chatState'

export const MOST_FILES = 10  // as in the server's `agentchat/attachments.py`

/** A file for the message. It is here, on the server, once it has an `id` and nothing failed. */
export interface DraftFile extends Omit<SentFile, 'id'> {
  /** What this page knows it by, also before the server has it. */
  key: string
  id: string | null
  state: 'arriving' | 'here' | 'failed'
  /** How much of it is on its way. */
  percent: number
  problem: string | null
}

/** What the owner has written for one chat and not sent. */
export interface Draft {
  text: string
  /** Waiting messages that were asked back, with no answer from the server.
   * It may have let go of them, and then their text is only here. */
  asked: { id: string; text: string; files?: SentFile[] }[]
  /** What was put into the cards of questions, by the question's id. */
  cards: Record<string, CardDraft>
  files: DraftFile[]
  /** What to say of files that were not taken. */
  filesNote?: string
}

export const NO_DRAFT: Draft = { text: '', asked: [], cards: {}, files: [] }

export function added(draft: Draft, text: string, files: SentFile[] = []): Draft {
  const all = !text.trim() ? draft.text : draft.text.trim() ? `${draft.text}\n\n${text}` : text
  return { ...draft, text: all, files: [...draft.files, ...files.map(arrived)] }
}

/** A file that the server has, as one of a draft. */
export function arrived(file: SentFile): DraftFile {
  return { ...file, key: file.id, state: 'here', percent: 100, problem: null }
}

export function isWritten(draft: Draft): boolean {
  return draft.text.trim() !== '' || draft.files.length > 0
}

/** Another text for each other draft; blank if nothing is written. */
export function written(draft: Draft): string {
  return [draft.text, ...draft.files.map(file => file.key)].join('\n')
}

/** Why a message with these files cannot go now; null if it can. */
export function whyFilesHold(files: DraftFile[]): string | null {
  if (files.length > MOST_FILES) return `A message can have at most ${MOST_FILES} files. Remove ${files.length - MOST_FILES}.`
  if (files.some(file => file.state === 'failed')) return 'A file did not arrive. Try it again or remove it, then send.'
  return files.some(file => file.state === 'arriving') ? 'You can send once the files have arrived.' : null
}

/** The draft once the chat shows what became of the messages asked back: one
 * that neither waits nor was sent is the owner's again. */
export function settled(draft: Draft, { state, items }: ChatViewState): Draft {
  if (!state) return draft
  const decided = draft.asked.filter(({ id }) => !state.queue.some(message => message.id === id))
  if (decided.length === 0) return draft
  const back = decided.filter(({ id }) => !items.some(item => item.id === id))
  return back.reduce((all, { text, files }) => added(all, text, files),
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
