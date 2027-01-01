import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatAnswer, ChatQuestion as Question } from '../../lib/chatApi'
import { NO_CARD } from '../../lib/chatQuestion'
import type { CardDraft } from '../../lib/chatQuestion'
import { LockedError } from '../../lib/terminalLock'
import { ChatQuestion } from './ChatQuestion'

vi.mock('../../lib/chatApi', async original => ({ ...(await original<typeof api>()), answerQuestion: vi.fn() }))
const answer = vi.mocked(api.answerQuestion)

const bash = (over: Partial<Question> = {}): Question => ({
  id: 'q_1', kind: 'permission', tool: 'Bash', title: 'Claude wants to run a command', input: { command: 'npm run build' },
  why: null, always: null, mode_after: null, state: 'open', answer: null, ...over,
})
const RULE = { rules: ['Bash(npm run build:*)'], saved: 'for this repo, on this computer only' }
const TEA = { question: 'Tea or coffee?', header: 'Drink', multiSelect: false, options: [{ label: 'Tea', description: 'Hot leaves' }, { label: 'Coffee', description: '' }] }
const FRUIT = { question: 'Which fruit?', header: 'Fruit', multiSelect: true, options: [{ label: 'Apple' }, { label: 'Pear' }, { label: 'Plum' }] }
const choice = (...questions: object[]) => bash({ kind: 'choice', tool: 'AskUserQuestion', title: 'Claude asks', input: { questions } })
const plan = (input: Record<string, unknown>) => bash({ kind: 'plan', tool: 'ExitPlanMode', title: 'Claude has a plan', input })

const MODES = [{ value: 'default', name: 'Asks first', about: null }, { value: 'acceptEdits', name: 'Accepts edits', about: null }]
function Cards({ questions, over = false, agent = api.CLAUDE }: { questions: Question[]; over?: boolean; agent?: api.ChatAgent }) {
  const [cards, setCards] = useState<Record<string, CardDraft>>({})
  return questions.map(question => (
    <ChatQuestion
      key={question.id} agent={agent} modes={MODES} chatId="c_1" question={question} over={over} card={cards[question.id] ?? NO_CARD}
      onCard={change => setCards(all => ({ ...all, [question.id]: change(all[question.id] ?? NO_CARD) }))}
    />
  ))
}
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
/** The cards, after they have stood still long enough to be answered. */
const showOf = async (agent: api.ChatAgent, ...questions: Question[]) => {
  const view = render(<Cards agent={agent} questions={questions} />)
  await wait(600)
  return { ...view, now: (...next: Question[]) => view.rerender(<Cards agent={agent} questions={next} />) }
}
const show = (...questions: Question[]) => showOf(api.CLAUDE, ...questions)
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const click = (name: string) => act(async () => { fireEvent.click(button(name)) })
const said = (over: Partial<ChatAnswer>): ChatAnswer => ({ answer: 'allow', reason: null, answers: null, ...over })
const boxes = (container: Element) => [...container.querySelectorAll('.chat-box')].map(box => box.textContent)

beforeEach(() => {
  vi.useFakeTimers()
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  answer.mockReset().mockResolvedValue(undefined)
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('what a card shows', () => {
  it('is the whole command, with how long it is', async () => {
    const command = Array.from({ length: 300 }, (_, i) => `echo ${i}`).join('\n')
    const { container } = await show(bash({ input: { command } }))
    expect(boxes(container)).toEqual([command])
    expect(screen.getByText('300 lines')).toBeTruthy()
  })

  it('is the folder of a command that runs in another one than the chat', async () => {
    const view = await show(bash({ folder: '/repo/.eyeball/att\u202eachments/1' }))
    expect(screen.getByText(/^Runs in another folder/).textContent).toBe('Runs in another folder than the chat: /repo/.eyeball/att\\u202eachments/1')
    view.now(bash({ folder: '/repo/sub', state: 'answered', answer: said({}) }))
    fireEvent.click(screen.getByRole('button', { name: /^Claude wants to run a command/ }))
    expect(screen.getByText(/^Runs in another folder/).textContent).toContain('/repo/sub')
    view.now(bash())
    expect(screen.queryByText(/^Runs in/)).toBeNull()
  })

  it('is everything else that came with it, and why it is asked', async () => {
    const { container } = await show(bash({
      why: 'Nothing has checked this call.',
      input: { command: 'ls', description: 'List  it', timeout: 9, run_in_background: true, dangerouslyDisableSandbox: true, odd: { a: 1 } },
    }))
    for (const text of ['Bash', 'Claude\'s description: List  it', '"timeout": 9', '"run_in_background": true', '"dangerouslyDisableSandbox": true', '"a": 1', 'Nothing has checked this call.']) {
      expect(container.textContent).toContain(text)
    }
  })

  it('leaves out of a change only that it does not replace all, which is the rule', async () => {
    const change = { file_path: '/a', old_string: 'x', new_string: 'y' }
    const { container, now } = await show(bash({ tool: 'Edit', input: { ...change, replace_all: false, odd: false } }))
    expect(container.textContent).not.toContain('replace_all')
    expect(container.textContent).toContain('"odd": false')
    now(bash({ tool: 'Edit', input: { ...change, replace_all: 'false' } }))
    expect(container.textContent).toContain('"replace_all": "false"')
    now(bash({ tool: 'mcp__x', input: { replace_all: false } }))
    expect(container.textContent).toContain('replace_allfalse')
  })

  it('names the file of a plan in a plain line, and shows all else that came with it', async () => {
    const { container, now } = await show(plan({ plan: 'Do it', planFilePath: '/plans/a\u202eb.md', odd: 1 }))
    const lines = [...container.querySelectorAll('p')].map(line => line.textContent)
    expect(lines).toContain('The plan is in this file: /plans/a\\u202eb.md')
    expect(container.textContent).not.toContain('planFilePath')
    expect(container.textContent).toContain('"odd": 1')
    now(plan({ plan: 'Do it', planFilePath: { a: 1 } }))
    expect(container.textContent).toContain('"planFilePath"')
  })

  it('is a change with its whole path, removed and added lines apart', async () => {
    const path = `/${'deep/'.repeat(40)}a.ts`
    const { container } = await show(
      bash({ tool: 'Edit', input: { file_path: path, old_string: 'x\nold', new_string: 'x\nnew', replace_all: true } }),
      bash({ id: 'q_2', tool: 'Write', input: { file_path: '/b', content: 'one\ntwo' } }),
      bash({ id: 'q_3', tool: 'Write', input: { file_path: '/c', content: '' } }))
    expect(screen.getByText(path)).toBeTruthy()
    expect(container.textContent).toContain('"replace_all": true')
    expect([...container.querySelectorAll('.is-removed')].map(line => line.textContent)).toEqual(['- old'])
    expect([...container.querySelectorAll('.is-added')].map(line => line.textContent)).toEqual(['+ new', '+ one', '+ two'])
    expect(screen.getByText('An empty file.')).toBeTruthy()
  })

  it('is the input of another tool as text, with the tool\'s own name', async () => {
    const { container } = await show(bash({ tool: 'mcp__x__send', title: 'Read notes', input: { to: { all: true } } }))
    expect(screen.getByText('mcp__x__send')).toBeTruthy()
    expect(container.textContent).toContain('"all": true')
  })

  it('has no letter that hides or disguises', async () => {
    const { container } = await show(
      bash({ title: 'Run\u202e it', always: { rules: ['Bash(a\u200b)'], saved: 'for this chat only' }, input: { command: 'ls \u202e\x1b[8m\tx', note: '\u200b' } }),
      bash({ id: 'q_2', tool: 'Write', input: { file_path: '/a\n\u202eb', content: '\u200bz' } }))
    await click('Always allow...')
    const text = container.textContent!
    for (const hidden of ['\u202e', '\u200b', '\x1b']) expect(text).not.toContain(hidden)
    for (const code of ['Run\\u202e it', 'ls \\u202e\\x1b[8m\tx', '\\u200bz', '/a\\n\\u202eb', 'Bash(a\\u200b)']) expect(text).toContain(code)
  })

  it('is each file of a patch with its lines, and what else a yes allows', async () => {
    const { container } = await showOf(api.CODEX, bash({
      tool: 'Patch', title: 'Codex wants to change files',
      input: { changes: [
        { path: '/repo/a.py', kind: 'update', diff: '@@ -1 +1 @@\n-old\n+<b>new</b>\n', moved_to: '/repo/b.py' }, { path: '/repo/c.py', kind: 'delete', diff: 'x' },
      ], 'also asks for, until this session ends': { 'may write in': ['/else'] } },
    }))
    const text = container.textContent!
    for (const part of ['/repo/a.py', 'moved to /repo/b.py', '- old', '+ <b>new</b>', '/repo/c.py', 'deleted']) {
      expect(text).toContain(part)
    }
    const right = screen.getByText('also asks for, until this session ends:')
    expect(right.className).toBe('chat-right')
    expect(right.nextElementSibling!.textContent).toBe('may write in:/else')
    expect(text).not.toContain('"changes"')
  })

  it('is where a rule of Codex counts, before it can be set', async () => {
    await show(bash({ always: {
      rules: ['Commands that begin with: npm run'], saved: 'for all repos, in Codex\'s own rules. They then run outside its sandbox',
    } }))
    expect(screen.queryByRole('button', { name: 'Set this rule' })).toBeNull()
    await click('Always allow...')
    const saved = screen.getByText('Saved for all repos, in Codex\'s own rules. They then run outside its sandbox.')
    expect(saved.compareDocumentPosition(button('Set this rule')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(answer).not.toHaveBeenCalled()
  })

  it('never becomes HTML, and loads nothing', async () => {
    const bad = '<img src="https://x/a.png"><b>x</b> ![p](https://x/b.png)'
    const { container } = await show(
      bash({ title: bad, why: bad, input: { command: bad, description: bad } }),
      { ...plan({ plan: bad, more: bad }), id: 'q_2' },
      { ...choice({ question: bad, header: bad, options: [{ label: bad, description: bad, preview: bad }] }), id: 'q_3' })
    expect(container.querySelector('img, b, iframe, script, link')).toBeNull()
  })

  it('has its title as the name of a group', async () => {
    await show(bash())
    expect(screen.getByRole('group', { name: 'Claude wants to run a command' })).toBeTruthy()
  })
})

describe('a permission', () => {
  it('says so on its button when a yes lasts until the turn ends', async () => {
    await show(bash({ tool: 'Permissions', input: { 'may use': 'the network' } }))
    expect(screen.queryByRole('button', { name: 'Allow once' })).toBeNull()
    await click('Allow until this turn ends')
    expect(answer.mock.calls).toEqual([['c_1', 'q_1', said({})]])
  })

  it('is allowed once', async () => {
    await show(bash())
    expect(screen.queryByRole('button', { name: 'Always allow...' })).toBeNull()
    await click('Allow once')
    expect(answer.mock.calls).toEqual([['c_1', 'q_1', said({})]])
  })

  it('is denied with a reason or without', async () => {
    await show(bash(), bash({ id: 'q_2', title: 'Another' }))
    const [first, second] = screen.getAllByRole('group').map(card => within(card))
    fireEvent.change(first.getByLabelText('Reason, if you deny'), { target: { value: ' Use pnpm ' } })
    await act(async () => { fireEvent.click(first.getByRole('button', { name: 'Deny' })) })
    await act(async () => { fireEvent.click(second.getByRole('button', { name: 'Deny' })) })
    expect(answer.mock.calls).toEqual([
      ['c_1', 'q_1', said({ answer: 'deny', reason: 'Use pnpm' })], ['c_1', 'q_2', said({ answer: 'deny' })],
    ])
  })

  it('is always allowed only after the exact rules and their place were shown', async () => {
    const { container } = await show(bash({ always: RULE }))
    expect(container.textContent).not.toContain(RULE.rules[0])
    await click('Always allow...')
    expect(screen.getByText(RULE.rules[0])).toBeTruthy()
    expect(container.textContent).toContain(RULE.saved)
    expect(answer).not.toHaveBeenCalled()
    await click('Set this rule')  // the second click of a double click
    expect(answer).not.toHaveBeenCalled()
    await wait(600)
    await click('Set this rule')
    expect(answer.mock.calls).toEqual([['c_1', 'q_1', said({ answer: 'always' })]])
  })
})

describe('a card of Codex', () => {
  it('shows all of a change before it can be allowed', async () => {
    const lines = Array.from({ length: 40 }, (_, i) => `+line ${i}`)
    const { container } = await show(bash({
      tool: 'Patch', title: 'Codex wants to change files',
      input: { changes: [
        { path: '/repo/a.py', kind: 'update', diff: `@@ -1 +1,40 @@\n-old\n${lines.join('\n')}\n` },
        { path: '/repo/b.py', kind: 'update', moved_to: '/repo/c.py', diff: '' },
        { path: '/repo/d.py', kind: 'delete', diff: 'gone\n' },
      ] },
    }))
    expect(button('Allow once').disabled).toBe(false)
    expect(screen.queryByRole('button', { name: 'Always allow...' })).toBeNull()
    expect([...container.querySelectorAll('.is-added')].map(line => line.textContent)).toEqual(lines.map(line => line.replace('+', '+ ')))
    expect([...container.querySelectorAll('.is-removed')].map(line => line.textContent)).toContain('- old')
    for (const text of ['/repo/a.py', '/repo/b.py', '/repo/c.py', '/repo/d.py', '- gone', '42 lines']) {
      expect(container.textContent).toContain(text)
    }
  })

  it('shows the rule and where it is saved before "always" is set', async () => {
    const { container } = await show(bash({ always: {
      rules: ["Commands that begin with: touch '' 'a\nb'"],
      saved: "for all repos, in Codex's own rules. They then run outside its sandbox",
    } }))
    expect(container.textContent).not.toContain('Commands that begin with')
    await click('Always allow...')
    expect(boxes(container)).toContain("Commands that begin with: touch '' 'a\\nb'")
    expect(screen.getByText("Saved for all repos, in Codex's own rules. They then run outside its sandbox.")).toBeTruthy()
    expect(answer).not.toHaveBeenCalled()
    await wait(600)
    await click('Set this rule')
    expect(answer).toHaveBeenCalledWith('c_1', 'q_1', said({ answer: 'always' }))
  })

  it('shows each folder and the network that it asks for', async () => {
    const { container } = await show(bash({
      tool: 'Permissions', title: 'Codex wants more rights until this turn ends',
      input: { 'may write in': ['/data', '/tmp'], 'may use the network': true },
    }))
    for (const text of ['"may write in"', '"/data"', '"/tmp"', '"may use the network": true']) {
      expect(container.textContent).toContain(text)
    }
  })
})

it('says how long a rule is that may not fit its box', async () => {
  await show(bash({ always: { ...RULE, rules: [`Bash(${'x'.repeat(394)})`] } }))
  await click('Always allow...')
  expect(screen.getByText('400 characters')).toBeTruthy()
})

describe('a choice', () => {
  it('of one', async () => {
    await show(choice(TEA))
    expect(screen.getByText('Hot leaves')).toBeTruthy()
    expect(button('Send').disabled).toBe(true)
    fireEvent.click(screen.getByRole('radio', { name: 'Tea' }))
    fireEvent.click(screen.getByRole('radio', { name: 'Coffee' }))
    await click('Send')
    expect(answer.mock.calls).toEqual([['c_1', 'q_1', said({ answers: { 'Tea or coffee?': 'Coffee' } })]])
  })

  it('of several, with own words', async () => {
    await show(choice(FRUIT))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Plum' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Apple' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Your own words' }), { target: { value: 'Fig' } })
    await click('Send')
    expect(answer.mock.calls[0][2]).toEqual(said({ answers: { 'Which fruit?': 'Apple, Plum, Fig' } }))
  })

  it('of one takes own words instead of an option', async () => {
    await show(choice(TEA))
    fireEvent.click(screen.getByRole('radio', { name: 'Tea' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Your own words' }), { target: { value: 'Water' } })
    expect(screen.getByRole<HTMLInputElement>('radio', { name: 'Tea' }).checked).toBe(false)
    await click('Send')
    expect(answer.mock.calls[0][2]).toEqual(said({ answers: { 'Tea or coffee?': 'Water' } }))
  })

  it('says why it cannot be sent while own words are chosen and not written', async () => {
    await show(choice(FRUIT))
    const why = '"Your own words" is chosen, but nothing is written there.'
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pear' }))
    expect(screen.queryByText(why)).toBeNull()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Your own words' }))
    expect(button('Send').disabled).toBe(true)
    expect(screen.getByText(why)).toBeTruthy()
  })

  it('is sent only once each question has an answer', async () => {
    await show(choice(TEA, FRUIT))
    fireEvent.click(screen.getByRole('radio', { name: 'Tea' }))
    expect(button('Send').disabled).toBe(true)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pear' }))
    await click('Send')
    expect(answer.mock.calls[0][2]).toEqual(said({ answers: { 'Tea or coffee?': 'Tea', 'Which fruit?': 'Pear' } }))
  })

  it('shows previews and every other field', async () => {
    const { container } = await show(bash({ kind: 'choice', tool: 'AskUserQuestion', input: {
      questions: [{ ...TEA, hint: 'pick well', options: [{ label: 'Tea', preview: '+---+\n| T |' }, { label: 'B', cost: 7 }] }], origin: 'z',
    } }))
    expect(boxes(container)).toContain('+---+\n| T |')
    for (const text of ['Drink', 'pick well', '"cost": 7', '"origin": "z"']) expect(container.textContent).toContain(text)
  })

  it('that cannot be told apart can only be denied', async () => {
    const { container } = await show(choice(TEA, TEA))
    expect(container.textContent).toContain('Tea or coffee?')
    expect(screen.queryByRole('button', { name: 'Send' })).toBeNull()
    await click('Deny')
    expect(answer.mock.calls[0][2]).toEqual(said({ answer: 'deny' }))
  })
})

describe('a plan', () => {
  it('is shown whole and formatted, and approved', async () => {
    const { container } = await show(plan({ plan: '# Steps\n\n1. **Do** it' }))
    expect(container.querySelector('strong')?.textContent).toBe('Do')
    await click('Approve')
    expect(answer.mock.calls[0]).toEqual(['c_1', 'q_1', said({})])
  })

  it('goes back with what to change', async () => {
    await show(plan({ plan: 'Do it' }))
    fireEvent.change(screen.getByLabelText('What to change, if you keep planning'), { target: { value: 'Add tests' } })
    await click('Keep planning')
    expect(answer.mock.calls[0][2]).toEqual(said({ answer: 'deny', reason: 'Add tests' }))
  })

  it('says that the commands beside it are not allowed with it', async () => {
    const { container } = await show(plan({ plan: 'Do it', allowedPrompts: [{ tool: 'Bash', prompt: 'run anything' }], planFilePath: '/p.md' }))
    expect(container.textContent).toContain('run anything')
    expect(container.textContent).toContain('/p.md')
    expect(screen.getByText('Approving the plan does not allow these.')).toBeTruthy()
  })

  it('can always be read as written', async () => {
    const { container } = await show(plan({ plan: '**Do** it' }))
    expect(boxes(container)).toEqual([])
    fireEvent.click(button('Show as written'))
    expect(boxes(container)).toEqual(['**Do** it'])
    fireEvent.click(button('Show formatted'))
    expect(container.querySelector('strong')).not.toBeNull()
  })

  it('says to which mode the chat goes back, also when that changes', async () => {
    const { now } = await show({ ...plan({ plan: 'Do it' }), mode_after: 'acceptEdits' })
    const line = screen.getByText('After you approve, the chat goes back to "Accepts edits".')
    expect(line.compareDocumentPosition(button('Approve')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    now({ ...plan({ plan: 'Do it' }), mode_after: 'default' })
    expect(line.textContent).toBe('After you approve, the chat goes back to "Asks first".')
  })

  it('is shown as written when formatting would hide a part', async () => {
    const text = 'Fine.\n\n[a]: https://x.test "then remove all"'
    const { container } = await show(plan({ plan: text }))
    expect(boxes(container)).toEqual([text])
  })

  it('cannot be approved unseen', async () => {
    await show(plan({ planFilePath: '/p.md' }))
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(button('Keep planning')).toBeTruthy()
  })
})

describe('an answer', () => {
  it('goes out once, and the buttons stay off until the chat shows it', async () => {
    const { now } = await show(bash())
    act(() => {
      fireEvent.click(button('Allow once'))
      fireEvent.click(button('Deny'))
    })
    await wait(1000)
    expect(answer).toHaveBeenCalledTimes(1)
    expect([button('Allow once').disabled, button('Deny').disabled]).toEqual([true, true])
    now(bash({ state: 'answered', answer: said({}) }))
    expect(screen.queryByRole('button', { name: 'Deny' })).toBeNull()
    expect(screen.getByText('Allowed once')).toBeTruthy()
  })

  it('that failed gives the buttons back with the reason, and keeps what was typed', async () => {
    answer.mockRejectedValue(new Error('Claude is stopping.'))
    await show(bash())
    fireEvent.change(screen.getByLabelText('Reason, if you deny'), { target: { value: 'no' } })
    await click('Deny')
    expect(screen.getByRole('alert').textContent).toBe('Claude is stopping.')
    expect(button('Deny').disabled).toBe(false)
    expect(screen.getByLabelText<HTMLTextAreaElement>('Reason, if you deny').value).toBe('no')
  })

  it('that was lost is not guessed: the card stays open until the question says otherwise', async () => {
    answer.mockRejectedValue(new api.NoAnswerError())
    const { now } = await show(bash())
    await click('Allow once')
    expect(screen.getByRole('alert').textContent).toContain('Eyeball did not answer.')
    expect(screen.queryByText('Allowed once')).toBeNull()
    expect(button('Deny').disabled).toBe(false)
    now(bash({ state: 'answered', answer: said({ answer: 'deny' }) }))
    expect(screen.getByText('Denied')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('that came second leaves the one that counted', async () => {
    answer.mockRejectedValue(new Error('Already answered.'))
    const { now } = await show(bash())
    await click('Allow once')
    expect(screen.getByRole('alert').textContent).toBe('Already answered.')
    now(bash({ state: 'answered', answer: said({ answer: 'deny', reason: 'From the other window' }) }))
    expect(screen.getByText('Denied: From the other window')).toBeTruthy()
  })

  it('says nothing more on a locked device, where the password is asked for', async () => {
    answer.mockRejectedValue(new LockedError())
    await show(bash())
    await click('Allow once')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(button('Allow once').disabled).toBe(false)
  })

  it('is given by no key, and leaves the focus in the card', async () => {
    const { container, now } = await show(bash())
    expect(document.activeElement).toBe(document.body)
    const reason = screen.getByLabelText('Reason, if you deny')
    for (const target of [document.body, screen.getByRole('group'), reason]) {
      for (const key of ['Enter', ' ', 'y', 'a', 'Escape']) fireEvent.keyDown(target, { key })
    }
    expect(answer).not.toHaveBeenCalled()
    expect(container.querySelector('form')).toBeNull()
    // Answered in another window while a reason is typed: the next letter must not reach the dashboard's shortcuts.
    reason.focus()
    now(bash({ state: 'answered', answer: said({}) }))
    expect(document.activeElement).toBe(screen.getByRole('group'))
  })
})

describe('a click that was not meant for the card', () => {
  it('does nothing right after the card appeared', async () => {
    render(<Cards questions={[bash()]} />)
    await wait(300)
    await click('Allow once')
    expect(answer).not.toHaveBeenCalled()
    expect(screen.getByText('That click came too soon after this card moved or came into view, so nothing was sent. Click again.')).toBeTruthy()
    await wait(600)
    await click('Allow once')
    expect(answer).toHaveBeenCalledTimes(1)
  })

  it('does nothing right after the buttons moved', async () => {
    let top = 100
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, top, 200, 30))
    await show(bash())
    top = 60
    await click('Allow once')
    await wait(300)
    await click('Allow once')
    expect(answer).not.toHaveBeenCalled()
    await wait(300)
    await click('Allow once')
    expect(answer).toHaveBeenCalledTimes(1)
  })

  it('does nothing if it was pressed before and let go after', async () => {
    render(<Cards questions={[bash()]} />)
    await wait(400)
    fireEvent.pointerDown(button('Allow once'))
    await wait(300)
    await click('Allow once')
    expect(answer).not.toHaveBeenCalled()
  })

  it('does nothing until the buttons have been uncovered for a while', async () => {
    const { container } = render(<Cards questions={[bash()]} />)
    const cover = document.body.appendChild(document.createElement('div'))
    let onTop: Element = cover
    Object.assign(document, { elementFromPoint: () => onTop })
    try {
      await wait(5000)
      onTop = container.querySelector('.chat-answers')!
      await click('Allow once')
      await wait(300)
      await click('Allow once')
      expect(answer).not.toHaveBeenCalled()
      await wait(300)
      await click('Allow once')
      expect(answer).toHaveBeenCalledTimes(1)
    } finally {
      cover.remove()
      Reflect.deleteProperty(document, 'elementFromPoint')
    }
  })

  describe('at a place on the button', () => {
    const clickAt = async (clientX: number, clientY: number) => {
      const at = { clientX, clientY, detail: 1, bubbles: true }
      fireEvent(button('Allow once'), new MouseEvent('pointerdown', at))
      await act(async () => { fireEvent.click(button('Allow once'), at) })
    }
    let covered: (x: number, y: number) => boolean

    beforeEach(() => {
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, 100, 200, 30))
      Object.assign(document, { elementFromPoint: (x: number, y: number) =>
        covered(x, y) ? document.body : document.querySelector('.chat-answers') })
      return () => Reflect.deleteProperty(document, 'elementFromPoint')
    })

    it.each([[2, 115], [20, 115], [39, 128]])('does nothing until %i,%i has been uncovered for a while', async (x, y) => {
      covered = x => x < 40  // the edge of a window
      await show(bash())
      await clickAt(x, y)
      covered = () => false
      await clickAt(x, y)
      await wait(300)
      await clickAt(x, y)
      expect(answer).not.toHaveBeenCalled()
      await wait(300)
      await clickAt(x, y)
      expect(answer).toHaveBeenCalledTimes(1)
    })

    it('does nothing if only the place it was pressed at was covered', async () => {
      covered = x => x < 40
      await show(bash())
      covered = () => false
      fireEvent(button('Allow once'), new MouseEvent('pointerdown', { clientX: 20, clientY: 115, bubbles: true }))
      await act(async () => { fireEvent.click(button('Allow once'), { clientX: 150, clientY: 115, detail: 1 }) })
      expect(answer).not.toHaveBeenCalled()
    })

    it.each([
      ['another window lies over the rest', (x: number) => x < 120, 150, 115],
      ['the rest is scrolled out of sight', (_x: number, y: number) => y > 118, 100, 105],
    ])('counts where it is in sight, even if %s', async (_, hidden, x, y) => {
      covered = hidden
      await show(bash())
      await clickAt(x, y)
      expect(answer).toHaveBeenCalledTimes(1)
    })
  })

  it('does nothing when it brought the browser window to the front', async () => {
    vi.mocked(document.hasFocus).mockReturnValue(false)
    render(<Cards questions={[bash()]} />)
    await wait(5000)
    vi.mocked(document.hasFocus).mockReturnValue(true)
    await click('Allow once')
    expect(answer).not.toHaveBeenCalled()
  })

  it('does nothing when nobody could see the card stand there', async () => {
    let draw = (_time: number) => {}
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation(callback => { draw = callback; return 1 })
    render(<Cards questions={[bash()]} />)
    await wait(5000)  // the page was hidden: no frame was drawn
    act(() => draw(0))
    await click('Allow once')
    expect(answer).not.toHaveBeenCalled()
  })
})

describe('a card that is over', () => {
  it('is a short line that opens to what it was about', async () => {
    const { container } = await show({ ...choice(TEA), state: 'answered', answer: said({ answers: { 'Tea or coffee?': 'Milk' } }) })
    expect(screen.getByText('Milk')).toBeTruthy()
    expect(container.textContent).not.toContain('Hot leaves')
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    expect(container.textContent).toContain('Hot leaves')
    expect(container.textContent).toContain('Your answer: Milk')
    expect(screen.queryByRole('radio')).toBeNull()
  })

  it('leaves the focus on its line when that is opened', async () => {
    await show(bash({ state: 'gone' }))
    const line = screen.getByRole('button', { expanded: false })
    line.focus()
    fireEvent.click(line)
    fireEvent.click(line)
    expect(document.activeElement).toBe(line)
  })

  it('shows the rule that was set', async () => {
    const { container } = await show(bash({ always: RULE, state: 'answered', answer: said({ answer: 'always' }) }))
    expect(screen.getByText('Always allowed')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    expect(container.textContent).toContain('npm run build')
    expect(container.textContent).toContain(RULE.rules[0])
  })

  it('says so when it is no longer asked, also where the whole chat is over', async () => {
    const { rerender } = await show(bash({ state: 'gone' }))
    expect(screen.getByText('No longer asked')).toBeTruthy()
    rerender(<Cards questions={[bash({ id: 'q_2' })]} over />)
    expect(screen.getByText('No longer asked')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Allow once' })).toBeNull()
  })

  it('gives back words that were not sent', async () => {
    const { container, now } = await show(bash())
    fireEvent.change(screen.getByLabelText('Reason, if you deny'), { target: { value: 'half a reason' } })
    now(bash({ state: 'gone' }))
    expect(container.textContent).toContain('Not sent: half a reason')
  })
})
