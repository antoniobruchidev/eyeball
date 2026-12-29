import { act, createEvent, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatState } from '../../lib/chatApi'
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
  const [draft, setDraft] = useState(start)
  return <ChatComposer id="c_1" state={state} draft={draft} onDraft={setDraft} />
}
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
      status: 'working', queue: [{ id: 'm_1', text: 'first' }, { id: 'm_2', text: 'second' }],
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
    render(<Held start="draft" state={state({ status: 'working', queue: [{ id: 'm_1', text: 'first' }] })} />)
    await click('Take back')
    expect(screen.getByRole('alert').textContent).toBe('That message has been sent.')
    expect(field().value).toBe('draft')
  })

  it('says what the waiting messages wait for', () => {
    const queue = [{ id: 'm_1', text: 'first' }]
    const { rerender } = render(<Held state={state({ status: 'working', queue })} />)
    expect(screen.getByText('Waits for its turn')).toBeTruthy()
    rerender(<Held state={state({ status: 'idle', queue })} />)
    expect(screen.getByText('Not sent. It goes out before your next message')).toBeTruthy()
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
