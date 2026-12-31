import { act, createEvent, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatState } from '../../lib/chatApi'
import type { Draft } from '../../lib/chatDraft'
import { ChatComposer } from './ChatComposer'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), sendMessage: vi.fn(), takeBack: vi.fn(), stopChat: vi.fn(),
}))
let speak: (words: string) => void
vi.mock('../VoiceButton', () => ({
  VoiceButton: ({ onText }: { onText: (words: string) => void }) => {
    speak = onText
    return <button type="button">mic</button>
  },
}))
const send = vi.mocked(api.sendMessage)
const takeBack = vi.mocked(api.takeBack)

const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', session_id: null, title: '', branch: null, status: 'idle', mode: null, modes: [], model: null,
  models: [], commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
})
const onToTerminal = vi.fn()
const UPLOADS = { pick: () => {}, attach: () => {}, again: () => {}, remove: () => {}, lost: () => {}, known: () => false }
const SPEECH = { busy: false, lost: null, onBusy: () => {}, onKeep: () => {}, onLost: () => {} }
function Held({ state, start = '' }: { state: ChatState; start?: string }) {
  const [draft, setDraft] = useState<Draft>({ text: start, asked: [], cards: {}, files: [] })
  return (
    <>
      <ChatComposer
        agent={api.CLAUDE} id="c_1" state={state} draft={draft} onDraft={setDraft} voice speech={SPEECH} uploads={UPLOADS} moving={false} hidden={false} starts={0} onToTerminal={onToTerminal}
      />
      <output>{draft.asked.map(message => message.id).join()}</output>
    </>
  )
}
const waits = (id: string, text: string, held = false) => ({ id, text, held })
const field = () => screen.getByRole<HTMLTextAreaElement>('textbox')
const type = (value: string) => fireEvent.change(field(), { target: { value } })
const press = (init: object) => act(async () => { fireEvent.keyDown(field(), { key: 'Enter', ...init }) })
const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })

beforeEach(() => {
  send.mockReset().mockResolvedValue('m_1')
  takeBack.mockReset()
  onToTerminal.mockReset()
  vi.mocked(api.stopChat).mockReset().mockResolvedValue(undefined)
})

describe('ChatComposer', () => {
  it('sends with Enter and empties the field', async () => {
    render(<Held state={state()} />)
    type('  hello\n')
    await press({})
    expect(send).toHaveBeenCalledWith('c_1', '  hello\n', [])
    expect(field().value).toBe('')
  })

  it('does not send with Shift+Enter, nor while a word is being composed', async () => {
    render(<Held state={state()} start="hello" />)
    await press({ shiftKey: true })
    await press({ isComposing: true })
    await press({ keyCode: 229 })  // Safari, for the Enter that ends the composing
    expect(send).not.toHaveBeenCalled()
    const event = createEvent.keyDown(field(), { key: 'Enter', shiftKey: true })
    fireEvent(field(), event)
    expect(event.defaultPrevented).toBe(false)
  })

  it('sends nothing blank, and one message for two quick presses', async () => {
    render(<Held state={state()} start={' \n'} />)
    await press({})
    expect(send).not.toHaveBeenCalled()
    type('once')
    await act(async () => {
      fireEvent.keyDown(field(), { key: 'Enter' })
      fireEvent.keyDown(field(), { key: 'Enter' })
    })
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('keeps what was typed while the message was on its way', async () => {
    let sent = (_id: string) => {}
    send.mockReturnValue(new Promise(resolve => { sent = resolve }))
    render(<Held state={state()} start="one" />)
    await press({})
    type('one two')
    await act(async () => { sent('m_1') })
    expect(field().value).toBe(' two')
  })

  it('shows that a message is on its way, and keeps the next one with its Enter', async () => {
    let sent = (_id: string) => {}
    send.mockReturnValue(new Promise(resolve => { sent = resolve }))
    render(<Held state={state()} start="one" />)
    await press({})
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Sending…' }).disabled).toBe(true)
    type('one two')
    await press({})
    expect(send).toHaveBeenCalledTimes(1)
    await act(async () => { sent('m_1') })
    expect(field().value).toBe(' two')
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Send' }).disabled).toBe(false)
  })

  it('says that a message may have arrived when the server gave no answer', async () => {
    send.mockRejectedValueOnce(new api.NoAnswerError())
    render(<Held state={state()} start="hello" />)
    await click('Send')
    expect(field().value).toBe('hello')
    expect(screen.getByRole('alert').textContent)
      .toBe('Eyeball did not answer. Your message may have arrived: look in the chat before you send it again.')
  })

  it('remembers a message whose taking back had no answer, until it is asked for again', async () => {
    takeBack.mockRejectedValueOnce(new api.NoAnswerError())
    render(<Held start="draft" state={state({ status: 'working', queue: [waits('m_1', 'first')] })} />)
    await click('Take back')
    expect(document.querySelector('output')!.textContent).toBe('m_1')
    expect(field().value).toBe('draft')
    // The first try did take it: the server does not have it now, and the state will say so.
    takeBack.mockRejectedValueOnce(new api.GoneError('That message is not waiting any more.'))
    await click('Take back')
    expect(document.querySelector('output')!.textContent).toBe('m_1')
    takeBack.mockResolvedValue({ text: 'first', files: [] })
    await click('Take back')
    expect(document.querySelector('output')!.textContent).toBe('')
    expect(field().value).toBe('draft\n\nfirst')
  })

  it('keeps the field and its buttons outside the box that the waiting messages scroll in', () => {
    render(<Held state={state({ status: 'working', queue: [waits('m_1', 'first')] })} />)
    const box = screen.getByText('first').closest('.chat-queue')!
    expect(box.contains(field())).toBe(false)
    expect(box.contains(screen.getByRole('button', { name: 'Stop' }))).toBe(false)
  })

  it('keeps the text and says why when it could not be sent', async () => {
    send.mockRejectedValueOnce(new Error('request too large'))
    render(<Held state={state()} start="hello" />)
    await click('Send')
    expect(field().value).toBe('hello')
    expect(screen.getByRole('alert').textContent).toBe('request too large')
    await click('Send')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(field().value).toBe('')
  })

  it('takes a waiting message back into the field, behind what is there', async () => {
    takeBack.mockResolvedValue({ text: 'second', files: [] })
    render(<Held start="draft" state={state({
      status: 'working', queue: [waits('m_1', 'first'), waits('m_2', 'second')],
    })} />)
    expect(screen.getByText('first')).toBeTruthy()
    const buttons = screen.getAllByRole('button', { name: 'Take back' })
    expect(buttons).toHaveLength(2)
    await act(async () => { fireEvent.click(buttons[1]) })
    expect(takeBack).toHaveBeenCalledWith('c_1', 'm_2')
    expect(field().value).toBe('draft\n\nsecond')
  })

  it('says so when it is too late to take one back', async () => {
    takeBack.mockRejectedValue(new Error('That message has been sent.'))
    render(<Held start="draft" state={state({ status: 'working', queue: [waits('m_1', 'first')] })} />)
    await click('Take back')
    expect(screen.getByRole('alert').textContent).toBe('That message has been sent.')
    expect(field().value).toBe('draft')
  })

  it('says what the waiting messages wait for', () => {
    render(<Held state={state({ status: 'working', queue: [waits('m_1', 'a', true), waits('m_2', 'b')] })} />)
    const [held, next] = [...document.querySelectorAll('.chat-waiting')].map(each => each.textContent)
    expect(held).toContain('Held back. Goes out with your next message.')
    expect(next).toContain('Waits for its turn.')
  })

  it('shows Stop while Claude works or asks, beside Send', async () => {
    const { rerender } = render(<Held state={state()} />)
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    rerender(<Held state={state({ status: 'asking' })} />)
    expect(screen.getByRole('button', { name: 'Stop' })).toBeTruthy()
    rerender(<Held state={state({ status: 'working' })} />)
    expect(screen.getByRole('button', { name: 'Send' })).toBeTruthy()
    await click('Stop')
    expect(api.stopChat).toHaveBeenCalledWith('c_1')
    vi.mocked(api.stopChat).mockRejectedValue(new Error('That did not work. Try again.'))
    await click('Stop')
    expect(screen.getByRole('alert').textContent).toBe('That did not work. Try again.')
  })
})

const commands = [
  { name: 'compact', description: 'Free up <i>context</i>' }, { name: 'context', description: 'Show it' }, { name: 'review', description: '' },
]
const options = () => screen.queryAllByRole('option').map(option => option.textContent)
const chosen = () => screen.getByRole('option', { selected: true }).textContent
const key = (name: string) => act(async () => { fireEvent.keyDown(field(), { key: name }) })

describe('commands', () => {
  it('are listed for a / at the start, while the first word can become one', () => {
    render(<Held state={state({ commands })} />)
    type('/')
    expect(options()).toEqual(['/compactFree up <i>context</i>', '/contextShow it', '/review'])
    type('/co')
    expect(options()).toHaveLength(2)
    expect(field().getAttribute('aria-activedescendant')).toBe(screen.getByRole('option', { selected: true }).id)
    for (const text of ['/compact x', '/x', 'see /co', '']) {
      type(text)
      expect(options()).toEqual([])
    }
  })

  it.each(['Tab', 'Enter'])('are chosen with the arrows and taken with %s, which sends nothing', async name => {
    render(<Held state={state({ commands })} />)
    type('/')
    await key('ArrowDown')
    expect(chosen()).toBe('/contextShow it')
    await key('ArrowUp')
    await key('ArrowUp')
    expect(chosen()).toBe('/review')
    await key(name)
    expect(field().value).toBe('/review ')
    expect(field().selectionStart).toBe(8)
    expect(options()).toEqual([])
    expect(send).not.toHaveBeenCalled()
    await press({})
    expect(send).toHaveBeenCalledWith('c_1', '/review ', [])
  })

  it('can be taken with a click, and the focus stays in the field', async () => {
    render(<Held state={state({ commands })} />)
    field().focus()
    type('/')
    const second = screen.getAllByRole('option')[1]
    expect(fireEvent.mouseDown(second)).toBe(false)
    fireEvent.click(second)
    expect(field().value).toBe('/context ')
    expect(document.activeElement).toBe(field())
  })

  it('go away with Escape, which closes nothing else, and with the focus', async () => {
    const heard = vi.fn()
    window.addEventListener('keydown', heard)
    render(<Held state={state({ commands })} />)
    type('/co')
    await key('Escape')
    window.removeEventListener('keydown', heard)
    expect(options()).toEqual([])
    expect(heard).not.toHaveBeenCalled()
    expect(field().value).toBe('/co')
    type('/com')
    expect(options()).toEqual([])
    type('')
    type('/')
    expect(options()).toHaveLength(3)
    fireEvent.blur(field())
    expect(options()).toEqual([])
  })

  it('leave Shift+Enter, and the Enter that ends a composed word, to the field', async () => {
    render(<Held state={state({ commands })} />)
    type('/co')
    await press({ shiftKey: true })
    await press({ isComposing: true })
    expect(field().value).toBe('/co')
  })
})

describe('a command that Claude does not list', () => {
  const words = (word: string) => screen.queryByText(`${word} works only in a terminal.`)

  it('is not sent at once, but opens in a terminal, or goes out all the same', async () => {
    render(<Held state={state({ session_id: 's_1', commands })} start="/login" />)
    await press({})
    await press({})
    expect(send).not.toHaveBeenCalled()
    expect(words('/login')).toBeTruthy()
    await click('Open in terminal')
    expect(onToTerminal).toHaveBeenCalledTimes(1)
    expect(field().value).toBe('/login')
    await click('Send anyway')
    expect(send.mock.calls).toEqual([['c_1', '/login', []]])
    expect(field().value).toBe('')
    expect(words('/login')).toBeNull()
  })

  it('is asked about for /tmp too, not for a path or a command that is listed', async () => {
    render(<Held state={state({ commands })} />)
    type('/tmp is full')
    await click('Send')
    expect(words('/tmp')).toBeTruthy()
    type('/etc/hosts is wrong')
    expect(words('/tmp')).toBeNull()
    await click('Send')
    expect(send).toHaveBeenLastCalledWith('c_1', '/etc/hosts is wrong', [])
    type('/compact keep the names')
    await click('Send')
    expect(send).toHaveBeenLastCalledWith('c_1', '/compact keep the names', [])
  })

  it('says why no terminal can be opened now', async () => {
    render(<Held state={state({ session_id: 's_1', status: 'working', commands })} start="/login" />)
    await press({})
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Open in terminal' }).disabled).toBe(true)
    expect(screen.getByText('Stop Claude or answer it first.')).toBeTruthy()
  })

  it('cannot be told while Claude is starting, so any command is kept until then', async () => {
    const { rerender } = render(<Held state={state({ status: 'starting' })} start="/compact now" />)
    await press({})
    expect(send).not.toHaveBeenCalled()
    expect(field().value).toBe('/compact now')
    expect(screen.getByText('Claude is still starting.')).toBeTruthy()
    expect(words('/compact')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Send anyway' })).toBeNull()
    rerender(<Held state={state({ commands })} />)
    expect(screen.queryByText('Claude is still starting.')).toBeNull()
    expect(words('/compact')).toBeNull()
    await press({})
    expect(send).toHaveBeenCalledWith('c_1', '/compact now', [])
  })

  it.each(['hello', '/etc/hosts is wrong'])('is not what %j is: that goes out while Claude is starting', async text => {
    render(<Held state={state({ status: 'starting' })} start={text} />)
    await press({})
    expect(send).toHaveBeenCalledWith('c_1', text, [])
  })
})

describe('spoken words', () => {
  it('come to the cursor of the draft as it is by then, and are not sent', () => {
    render(<Held state={state()} />)
    field().focus()
    type('fix the test')
    field().setSelectionRange(4, 7)
    act(() => speak('that slow'))
    expect(field().value).toBe('fix that slow test')
    expect(field().selectionStart).toBe(13)
    expect(send).not.toHaveBeenCalled()
  })

  it('come to the end of a draft that the cursor has not been in', () => {
    render(<Held state={state()} start="one" />)
    field().setSelectionRange(0, 0)
    act(() => speak('two'))
    expect(field().value).toBe('one two')
  })

  it('take the focus from the microphone, not from elsewhere', () => {
    render(<><input aria-label="other" /><Held state={state()} /></>)
    const other = screen.getByLabelText('other')
    const written = screen.getByLabelText('Write to Claude')
    other.focus()
    act(() => speak('one'))
    expect(document.activeElement).toBe(other)
    screen.getByRole('button', { name: 'mic' }).focus()
    act(() => speak('two'))
    expect(document.activeElement).toBe(written)
  })
})
