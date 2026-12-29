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
const send = vi.mocked(api.sendMessage)
const takeBack = vi.mocked(api.takeBack)

const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', session_id: null, title: '', branch: null, status: 'idle', mode: null, model: null,
  models: [], commands: [], queue: [], background: [], reason: null, ...over,
})
function Held({ state, start = '' }: { state: ChatState; start?: string }) {
  const [draft, setDraft] = useState<Draft>({ text: start, asked: [], cards: {} })
  return (
    <>
      <ChatComposer id="c_1" state={state} draft={draft} onDraft={setDraft} />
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
  vi.mocked(api.stopChat).mockReset().mockResolvedValue(undefined)
})

describe('ChatComposer', () => {
  it('sends with Enter and empties the field', async () => {
    render(<Held state={state()} />)
    type('  hello\n')
    await press({})
    expect(send).toHaveBeenCalledWith('c_1', '  hello\n')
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
    takeBack.mockResolvedValue('first')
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
    takeBack.mockResolvedValue('second')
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
