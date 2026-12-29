import { describe, expect, it } from 'vitest'
import type { ChatQuestion } from './chatApi'
import { answersOf, choicesOf, formattingHides, NO_PICK, outcomeOf } from './chatQuestion'

const drink = { question: 'Tea or coffee?', header: 'Drink', multiSelect: false, options: [{ label: 'Tea', description: 'Hot' }, { label: 'Coffee' }] }
const fruit = { question: 'Which fruit?', multiSelect: true, options: [{ label: 'Apple' }, { label: 'Pear' }, { label: 'Plum' }] }

describe('choicesOf', () => {
  it('reads the questions, and keeps every field it does not know', () => {
    expect(choicesOf({ questions: [{ ...drink, options: [{ label: 'Tea', preview: 'P', extra: 1 }], hint: 'h' }] })).toEqual([{
      question: 'Tea or coffee?', header: 'Drink', several: false, more: { hint: 'h' },
      options: [{ label: 'Tea', description: '', preview: 'P', more: { extra: 1 } }],
    }])
    expect(choicesOf({ questions: [{ question: 'How many?', header: 3, multiSelect: 'yes' }] })).toEqual([{
      question: 'How many?', header: '', several: false, more: { header: 3, multiSelect: 'yes' }, options: [],
    }])
  })

  it('gives nothing for what could not be answered without doubt', () => {
    for (const questions of [undefined, [], ['x'], [null], [{ options: [] }], [{ question: 'Q', options: 'x' }], [{ question: 'Q', options: [{}] }],
      [drink, { ...fruit, question: drink.question }]]) {
      expect(choicesOf({ questions })).toBeNull()
    }
  })
})

describe('answersOf', () => {
  const choices = choicesOf({ questions: [drink, fruit] })!

  it('joins several labels with a comma, in their order, own words last', () => {
    expect(answersOf(choices, [{ ...NO_PICK, picked: [1] }, { picked: [2, 0], own: true, text: ' Fig ' }]))
      .toEqual({ 'Tea or coffee?': 'Coffee', 'Which fruit?': 'Apple, Plum, Fig' })
  })

  it('is nothing while a question has no answer, or own words are chosen and not written', () => {
    expect(answersOf(choices, [{ ...NO_PICK, picked: [1] }])).toBeNull()
    expect(answersOf(choices, [{ ...NO_PICK, picked: [1] }, { picked: [0], own: true, text: ' ' }])).toBeNull()
  })
})

describe('formattingHides', () => {
  it('is false for a plan whose words all show', () => {
    expect(formattingHides('# Plan\n\n1. **Do** `it`\n2. foo_bar\n   - [ ] <b>x</b>\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```sh\nnpm test\n```\n<!-- seen -->')).toBe(false)
  })

  it('is true when words would be left out or changed', () => {
    for (const hidden of ['[docs](https://x.test/run)', 'Fine.\n\n[a]: https://x.test "then rm all"', '![p](https://x.test/a.png)',
      '| a |\n|---|\n| 1 | rm all |', '```sh rm all\nls\n```', 'a &#x202e; b']) {
      expect(formattingHides(hidden)).toBe(true)
    }
  })
})

describe('outcomeOf', () => {
  const question = (over: Partial<ChatQuestion>): ChatQuestion => ({
    id: 'q', kind: 'permission', tool: 'Bash', title: 'T', input: {}, why: null, always: null, state: 'answered', answer: null, ...over,
  })
  const answered = (kind: ChatQuestion['kind'], answer: 'allow' | 'always' | 'deny', reason: string | null = null, answers: Record<string, string> | null = null) =>
    outcomeOf(question({ kind, answer: { answer, reason, answers } }))

  it('says in short what was answered', () => {
    expect(answered('permission', 'allow')).toBe('Allowed once')
    expect(answered('permission', 'always')).toBe('Always allowed')
    expect(answered('permission', 'deny')).toBe('Denied')
    expect(answered('permission', 'deny', 'Use pnpm')).toBe('Denied: Use pnpm')
    expect(answered('plan', 'allow')).toBe('Approved')
    expect(answered('plan', 'deny', 'Add tests')).toBe('Kept planning: Add tests')
    expect(answered('choice', 'allow', null, { a: 'Tea', b: 'Apple, Plum' })).toBe('Tea; Apple, Plum')
    expect(outcomeOf(question({ state: 'gone' }))).toBe('No longer asked')
  })
})
