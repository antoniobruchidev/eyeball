import type { ChatQuestion } from './chatApi'

/** What a question's card is made of, apart from its looks. */

type Fields = Record<string, unknown>

/** `more`: every field that has no place of its own. */
export interface Option { label: string; description: string; preview: string; more: Fields }
/** Without options it takes own words only. */
export interface Choice { question: string; header: string; several: boolean; options: Option[]; more: Fields }

/** The questions of an AskUserQuestion. Null if its shape is not known, or if two questions, or two options of one,
 * have the same text: the answers go by that. */
export function choicesOf(input: Fields): Choice[] | null {
  const { questions } = input
  if (!Array.isArray(questions) || questions.length === 0) return null
  const choices = questions.map(choiceOf)
  if (!choices.every(choice => choice !== null)) return null
  return new Set(choices.map(choice => choice.question)).size === choices.length ? choices : null
}

function choiceOf(from: unknown): Choice | null {
  if (!isFields(from) || typeof from.question !== 'string') return null
  const { question, options: listed = [], ...others } = from
  if (!Array.isArray(listed)) return null
  const options = listed.map(optionOf)
  if (!options.every(option => option !== null)) return null
  if (new Set(options.map(option => option.label)).size < options.length) return null
  const { texts: { header }, more } = textsOf(others, ['header'])
  const { multiSelect, ...rest } = more
  const known = multiSelect === undefined || typeof multiSelect === 'boolean'
  return { question, header, several: multiSelect === true, options, more: known ? rest : more }
}

function optionOf(from: unknown): Option | null {
  if (!isFields(from) || typeof from.label !== 'string') return null
  const { label, ...others } = from
  const { texts, more } = textsOf(others, ['description', 'preview'])
  return { label, ...texts, more }
}

const isFields = (value: unknown): value is Fields => typeof value === 'object' && value !== null

/** The named fields that are text, '' for one that is not there, and all the others. */
function textsOf<Name extends string>(fields: Fields, names: Name[]) {
  const more = { ...fields }
  const texts = {} as Record<Name, string>
  for (const name of names) {
    const value = fields[name]
    texts[name] = typeof value === 'string' ? value : ''
    if (typeof value === 'string') delete more[name]
  }
  return { texts, more }
}

/** What is chosen for one question: options by their place, and own words. */
export interface Pick { picked: number[]; own: boolean; text: string }
export const NO_PICK: Pick = { picked: [], own: false, text: '' }

/** What the owner has put into a card and not sent. */
export interface CardDraft { reason: string; picks: Pick[] }
export const NO_CARD: CardDraft = { reason: '', picks: [] }

/** The answers by question, several joined as Claude Code does it. Null while one is missing. */
export function answersOf(choices: Choice[], picks: Pick[]): Record<string, string> | null {
  const answers = choices.map(({ question, options }, i): [string, string] => {
    const { picked, own, text } = picks[i] ?? NO_PICK
    const words = text.trim()
    if (own && !words) return [question, '']
    const labels = options.filter((_, place) => picked.includes(place)).map(option => option.label)
    return [question, [...labels, ...(own ? [words] : [])].join(', ')]
  })
  return answers.every(([, answer]) => answer.trim()) ? Object.fromEntries(answers) : null
}

/** Whether own words are chosen for a question, and not written. */
export const lacksWords = (picks: Pick[]) => picks.some(({ own, text }) => own && !text.trim())

/** What a yes to a permission is called: it says so where it lasts longer than this once. */
export function allowWords({ tool, input }: ChatQuestion): string {
  // As the server's `codex_questions.py` makes these, and as the phone's `chatAsk.ts` says it: change them together.
  if (tool === 'Permissions') return 'Allow until this turn ends'
  return 'also asks for, until this session ends' in input ? 'Allow until this session ends' : 'Allow once'
}

/** What became of a question that is over, in short. */
export function outcomeOf(question: ChatQuestion): string {
  const { kind, state, answer } = question
  if (state === 'answered' && answer) {
    const plan = kind === 'plan'
    switch (answer.answer) {
      case 'deny': return (plan ? 'Kept planning' : 'Denied') + (answer.reason ? `: ${answer.reason}` : '')
      case 'always': return 'Always allowed'
      case 'allow':
        if (answer.answers) return Object.values(answer.answers).join('; ')
        return plan ? 'Approved' : allowWords(question).replace('Allow', 'Allowed')
    }
  }
  return 'No longer asked'
}

/** The words on a card that is over which are in no answer, so that they are not lost. */
export function unsentOf({ answer }: ChatQuestion, { reason, picks }: CardDraft): string[] {
  const sent = [answer?.reason, ...Object.values(answer?.answers ?? {})].join('\n')
  return [reason, ...picks.map(pick => pick.text)].map(text => text.trim()).filter(text => text && !sent.includes(text))
}
