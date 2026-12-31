import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatFrame, ChatItem, ChatState } from '../../lib/chatApi'
import type { Draft } from '../../lib/chatDraft'
import { NO_DRAFT } from '../../lib/chatDraft'
import type { ChatViewState } from '../../lib/chatState'
import { ChatView } from './ChatView'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), chatTicket: vi.fn(), openChatSocket: vi.fn(), earlier: vi.fn(),
  answerQuestion: vi.fn(),
}))

let views: Map<string, ChatViewState>
let socket: { onmessage?: (event: { data: string }) => void; onclose?: (event: { code: number }) => void; close(): void }
const gives = (frame: ChatFrame) => act(() => socket.onmessage?.({ data: JSON.stringify(frame) }))
const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', session_id: null, title: '', branch: null, status: 'idle', mode: null, modes: [], model: null,
  models: [], commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
})
const reply = (id: string, text = id, done = true): ChatItem => ({ id, t: 'reply', text, done })
const REST = {
  uploads: { pick: () => {}, attach: () => {}, again: () => {}, remove: () => {}, lost: () => {}, known: () => false },
  hidden: false, onLive: () => {}, voice: false,
  speech: { busy: false, lost: null, onBusy: () => {}, onKeep: () => {}, onLost: () => {} }, terminalLock: 'none', onTerminal: () => {}, onChat: () => {},
  onMoved: () => {}, onResumed: () => {},
} as const
const show = async (props: Partial<Parameters<typeof ChatView>[0]> = {}) => {
  const view = render(<ChatView agent={api.CLAUDE} id="c_1" views={views} draft={NO_DRAFT} onDraft={() => {}} {...REST} {...props} />)
  await act(async () => {})
  return view
}
/** Each item is 100 high in a list of 200, as jsdom lays nothing out. */
const layOut = (list: Element) => {
  Object.defineProperty(list, 'clientHeight', { configurable: true, get: () => 200 })
  Object.defineProperty(list, 'scrollHeight', {
    configurable: true, get: () => list.querySelectorAll('.chat-item').length * 100,
  })
}

beforeEach(() => {
  views = new Map()
  vi.mocked(api.chatTicket).mockReset().mockResolvedValue('t')
  vi.mocked(api.earlier).mockReset()
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(() => {
    socket = { close() {} }
    return socket as unknown as WebSocket
  })
})

let resized: () => void
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { resized = callback }
    observe() {}
    disconnect() {}
  })
})
afterEach(() => { vi.unstubAllGlobals() })

describe('ChatView', () => {
  it('follows new text only while scrolled to the end', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    layOut(list)
    gives({ f: 'snapshot', state: state(), items: ['1', '2', '3', '4'].map(id => reply(id)), earlier: false })
    expect(list.scrollTop).toBe(400)

    list.scrollTop = 50
    fireEvent.scroll(list)
    gives({ f: 'item', item: reply('5') })
    expect(list.scrollTop).toBe(50)

    list.scrollTop = 300
    fireEvent.scroll(list)
    gives({ f: 'item', item: reply('6') })
    expect(list.scrollTop).toBe(600)
  })

  it('stays with an action unfolded at the end when more comes', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    Object.defineProperty(list, 'clientHeight', { configurable: true, get: () => 200 })
    Object.defineProperty(list, 'scrollHeight', {
      configurable: true, get: () => 400 + container.querySelectorAll('pre').length * 300,
    })
    gives({
      f: 'snapshot', state: state(), earlier: false,
      items: [{ id: 'a', t: 'action', tool: 'Bash', input: { command: 'ls' }, result: 'x', failed: false, done: true }],
    })
    list.scrollTop = 200
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    gives({ f: 'item', item: reply('1') })
    expect(list.scrollTop).toBe(200)
    // Folded, the end is in sight again.
    fireEvent.click(screen.getByRole('button', { expanded: true }))
    gives({ f: 'item', item: reply('2') })
    expect(list.scrollTop).toBe(400)
  })

  it('puts earlier messages that came while another tab was shown on top once it is seen again', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    layOut(list)
    gives({ f: 'snapshot', state: state(), items: ['3', '4', '5', '6'].map(id => reply(id)), earlier: true })
    list.scrollTop = 30
    fireEvent.scroll(list)
    let page = (_page: { items: ChatItem[]; earlier: boolean }) => {}
    vi.mocked(api.earlier).mockReturnValue(new Promise(resolve => { page = resolve }))
    fireEvent.click(screen.getByRole('button', { name: 'Earlier messages' }))
    for (const size of ['clientHeight', 'scrollHeight']) {
      Object.defineProperty(list, size, { configurable: true, get: () => 0 })
    }
    await act(async () => { page({ items: [reply('1'), reply('2')], earlier: false }) })
    expect(container.querySelectorAll('.md')).toHaveLength(4)
    layOut(list)
    await act(async () => { resized() })
    expect(container.querySelectorAll('.md')).toHaveLength(6)
    expect(list.scrollTop).toBe(230)
  })

  it('answers a question under its own id', async () => {
    vi.useFakeTimers()
    await show()
    const ask = (id: string): ChatItem => ({ id, t: 'question', question: {
      id, kind: 'permission', tool: 'Bash', title: 'Claude wants to run a command', input: { command: id }, why: null, always: null, mode_after: null,
      state: 'open', answer: null,
    } })
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    gives({ f: 'snapshot', state: state({ status: 'asking' }), items: [ask('q_1')], earlier: false })
    gives({ f: 'item', item: ask('q_2') })
    await act(async () => { await vi.advanceTimersByTimeAsync(600) })
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Deny' })[1]) })
    expect(vi.mocked(api.answerQuestion).mock.calls).toEqual([['c_1', 'q_2', { answer: 'deny', reason: null, answers: null }]])
    // The first is as it was.
    expect(screen.getAllByRole<HTMLButtonElement>('button', { name: 'Allow once' }).map(each => each.disabled)).toEqual([false, true])
    vi.useRealTimers()
  })

  it('follows to a question at the end, with older ones above it', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    layOut(list)
    const ask = (id: string, state: 'open' | 'answered'): ChatItem => ({ id, t: 'question', question: {
      id, kind: 'permission', tool: 'Bash', title: 'Run it?', input: {}, why: null, always: null, mode_after: null, state,
      answer: state === 'open' ? null : { answer: 'allow', reason: null, answers: null },
    } })
    gives({ f: 'snapshot', state: state(), items: [reply('1'), ask('q_1', 'answered'), reply('2'), reply('3')], earlier: false })
    expect(list.scrollTop).toBe(400)
    gives({ f: 'item', item: ask('q_2', 'open') })
    expect(list.scrollTop).toBe(500)
  })

  it('begins at the top of a question that is taller than the list, once', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    layOut(list)
    const size = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(900)
    const top = vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) {
      return this === list ? 40 : 300  // the card's is from the list's top, since the list is positioned
    })
    gives({ f: 'snapshot', state: state(), earlier: false, items: [reply('1'), reply('2'), reply('3'), { id: 'q', t: 'question', question: {
      id: 'q', kind: 'plan', tool: 'ExitPlanMode', title: 'Plan', input: { plan: 'x' }, why: null, always: null, mode_after: null, state: 'open', answer: null,
    } }] })
    expect(list.scrollTop).toBe(300)
    gives({ f: 'item', item: reply('4') })
    expect(list.scrollTop).toBe(500)
    size.mockRestore()
    top.mockRestore()
  })

  it('no longer asks once the chat is over', async () => {
    await show()
    gives({ f: 'snapshot', earlier: false, state: state({ status: 'ended' }), items: [{ id: 'q', t: 'question', question: {
      id: 'q', kind: 'permission', tool: 'Bash', title: 'Run it?', input: {}, why: null, always: null, mode_after: null, state: 'open', answer: null,
    } }] })
    expect(screen.getByText('No longer asked')).toBeTruthy()
  })

  it('puts a message whose taking back had no answer into the field, once', async () => {
    const lost = { id: 'm_1', text: 'waited' }
    function Held() {
      const [draft, setDraft] = useState<Draft>({ text: 'draft', asked: [lost], cards: {}, files: [] })
      return <ChatView agent={api.CLAUDE} id="c_1" views={views} draft={draft} onDraft={(_, change) => setDraft(change)} {...REST} />
    }
    render(<Held />)
    await act(async () => {})
    const field = () => screen.getByRole<HTMLTextAreaElement>('textbox').value
    gives({ f: 'snapshot', state: state({ queue: [{ ...lost, held: false }] }), items: [], earlier: false })
    expect(field()).toBe('draft')
    gives({ f: 'state', state: state() })
    expect(field()).toBe('draft\n\nwaited')
    gives({ f: 'state', state: state() })
    expect(field()).toBe('draft\n\nwaited')
  })

  it('loads earlier messages on top without moving what is being read', async () => {
    const { container } = await show()
    const list = container.querySelector('.chat-list')!
    layOut(list)
    gives({ f: 'snapshot', state: state(), items: ['3', '4', '5', '6'].map(id => reply(id)), earlier: true })
    list.scrollTop = 30
    fireEvent.scroll(list)
    let page = (_page: { items: ChatItem[]; earlier: boolean }) => {}
    vi.mocked(api.earlier).mockReturnValue(new Promise(resolve => { page = resolve }))
    const button = screen.getByRole<HTMLButtonElement>('button', { name: 'Earlier messages' })
    fireEvent.click(button)
    fireEvent.click(button)
    expect(vi.mocked(api.earlier).mock.calls).toEqual([['c_1', '3']])
    gives({ f: 'item', item: reply('7') })
    await act(async () => { page({ items: [reply('1'), reply('2'), reply('3')], earlier: false }) })
    expect([...container.querySelectorAll('.md')].map(el => el.textContent)).toEqual(['1', '2', '3', '4', '5', '6', '7'])
    expect(list.scrollTop).toBe(230)
    expect(screen.queryByRole('button', { name: 'Earlier messages' })).toBeNull()
  })

  it('says why earlier messages could not be loaded, and lets try again', async () => {
    await show()
    gives({ f: 'snapshot', state: state(), items: [reply('3')], earlier: true })
    vi.mocked(api.earlier).mockRejectedValue(new Error('That message is not in this session.'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Earlier messages' })) })
    expect(screen.getByRole('alert').textContent).toBe('That message is not in this session.')
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Earlier messages' }).disabled).toBe(false)
  })

  it('says what Claude does, and when the connection is lost', async () => {
    await show()
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe('Connecting…')
    gives({ f: 'snapshot', state: state({ status: 'working' }), items: [], earlier: false })
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe('Claude is working…')
    act(() => socket.onclose?.({ code: 1006 }))
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe('Connection lost. Trying again…')
  })

  it('shows an ended chat with its reason, no field, and the words that never went out', async () => {
    await show({ draft: { text: 'half a thought', asked: [], cards: {}, files: [] } })
    gives({
      f: 'snapshot', items: [reply('1')], earlier: false,
      state: state({ status: 'ended', reason: 'Claude ended with exit code 1.', queue: [{ id: 'm', text: 'waited', held: false }] }),
    })
    expect(screen.getByRole('status', { name: 'Chat' }).textContent)
      .toBe('This chat has ended. Claude ended with exit code 1.')
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Take back' })).toBeNull()
    expect(screen.getByText('waited')).toBeTruthy()
    expect(screen.getByText('half a thought')).toBeTruthy()
  })

  it('still says why once the server has dropped the chat', async () => {
    vi.useFakeTimers()
    await show()
    const reason = 'Nobody used this chat for 8 hours.'
    gives({ f: 'snapshot', state: state(), items: [], earlier: false })
    gives({ f: 'state', state: state({ status: 'ended', reason }) })
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    act(() => socket.onclose?.({ code: 1013 }))
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    expect(api.chatTicket).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe(`This chat has ended. ${reason}`)
    vi.useRealTimers()
  })

  it('shows a chat that is gone as ended', async () => {
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    const onLive = vi.fn()
    await show({ onLive })
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe('This chat has ended.')
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(onLive).toHaveBeenLastCalledWith('c_1', { state: null, connected: false, gone: true, news: '' })
  })
})
