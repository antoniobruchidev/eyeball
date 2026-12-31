import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatItem, ChatRow, ChatState } from '../../lib/chatApi'
import * as lockLib from '../../lib/terminalLock'
import { ChatPanel } from './ChatPanel'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), listChats: vi.fn(), closeChat: vi.fn(), chatTicket: vi.fn(),
  openChatSocket: vi.fn(), answerQuestion: vi.fn(), toTerminal: vi.fn(), openChat: vi.fn(), speak: vi.fn(),
}))
const list = vi.mocked(api.listChats)
const close = vi.mocked(api.closeChat)

const row = (id: string, over: Partial<ChatRow> = {}): ChatRow => ({
  id, agent: 'claude', session_id: null, title: `Chat ${id}`, branch: null, status: 'idle', mode: null, modes: [], model: null,
  models: [], background: [], handoffs: [], reason: null, ...over,
})
type Socket = { onmessage?: (event: { data: string }) => void; onclose?: (event: { code: number }) => void; close(): void }
let sockets: Record<string, Socket>
const gives = (id: string, over: Partial<ChatState> = {}, items: ChatItem[] = []) => act(() => sockets[id].onmessage?.({
  data: JSON.stringify({
    f: 'snapshot', items, earlier: false,
    state: { ...row(id), queue: [], commands: [], ...over },
  }),
}))
const show = async (props: Partial<Parameters<typeof ChatPanel>[0]> = {}) => {
  const view = render(<ChatPanel agent={api.CLAUDE} {...props} />)
  await act(async () => {})
  return view
}
const tab = (name: RegExp | string) => screen.getByRole('tab', { name })
const closeTab = (name: string) => act(async () => { fireEvent.click(screen.getByRole('button', { name: `Close ${name}` })) })
const poll = () => act(async () => { await vi.advanceTimersByTimeAsync(5000) })
const confirm = vi.fn()

beforeEach(() => {
  vi.useFakeTimers()
  sockets = {}
  list.mockReset().mockResolvedValue([])
  close.mockReset().mockResolvedValue(undefined)
  vi.mocked(api.chatTicket).mockReset().mockImplementation(async id => id)
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(id => {
    sockets[id] = { close() {} }
    return sockets[id] as unknown as WebSocket
  })
  confirm.mockReset().mockReturnValue(true)
  vi.stubGlobal('confirm', confirm)
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('tabs', () => {
  it('has one for each chat, with a dot for one that asks', async () => {
    list.mockResolvedValue([row('a'), row('b', { title: '' }), row('c')])
    await show()
    expect(screen.getAllByRole('tab').map(each => each.textContent)).toEqual(['Chat a', 'New chat', 'Chat c'])
    gives('a', { status: 'asking' })
    expect(within(tab(/Chat a/)).getByRole('img', { name: 'waits for your answer' })).toBeTruthy()
    expect(within(tab('Chat c')).queryByRole('img')).toBeNull()
  })

  it('tells whether any chat asks something, by its socket or by the list', async () => {
    const onAsking = vi.fn()
    list.mockResolvedValue([row('a'), row('b')])
    await show({ onAsking })
    expect(onAsking).toHaveBeenLastCalledWith(false)
    gives('a', { status: 'asking' })
    expect(onAsking).toHaveBeenLastCalledWith(true)
    gives('a')
    expect(onAsking).toHaveBeenLastCalledWith(false)
    list.mockResolvedValue([row('a'), row('b', { status: 'asking' })])
    await poll()
    expect(onAsking).toHaveBeenLastCalledWith(true)
  })

  it('announces a new question, also one of a chat that is not shown', async () => {
    list.mockResolvedValue([row('a'), row('b')])
    await show()
    const ask = (id: string, title: string): ChatItem => ({ id, t: 'question', question: {
      id, kind: 'permission', tool: 'Bash', title, input: {}, why: null, always: null, mode_after: null, state: 'open', answer: null,
    } })
    const news = () => screen.getByRole('status', { name: 'Questions' }).textContent
    fireEvent.click(tab('Chat a'))
    expect(news()).toBe('')
    gives('a', { status: 'asking' }, [ask('1', 'Run it?')])
    expect(news()).toBe('Run it?')
    gives('b', { status: 'asking' }, [ask('2', 'Edit it?'), ask('3', 'Write it?')])
    expect(news()).toBe('Run it? Chat b: 2 questions are open. The newest: Write it?')
    gives('b', { status: 'ended' }, [ask('2', 'Edit it?')])
    expect(news()).toBe('Run it?')
  })

  it('keeps what was typed on a card through another tab, a lost connection and a lock', async () => {
    vi.spyOn(lockLib, 'hasToken').mockReturnValue(true)
    let changed = () => {}
    vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { changed = fn; return () => {} })
    list.mockResolvedValue([row('a'), row('b')])
    await show({ terminalLock: 'required' })
    const item: ChatItem = { id: 'q', t: 'question', question: {
      id: 'q', kind: 'permission', tool: 'Bash', title: 'Run it?', input: { command: 'ls' }, why: null, always: null, mode_after: null, state: 'open', answer: null,
    } }
    const reason = () => screen.getByLabelText<HTMLTextAreaElement>('Reason, if you deny').value
    fireEvent.click(tab('Chat a'))
    gives('a', { status: 'asking' }, [item])
    fireEvent.change(screen.getByLabelText('Reason, if you deny'), { target: { value: 'not now' } })
    fireEvent.click(tab('Chat b'))
    fireEvent.click(tab(/Chat a/))
    expect(reason()).toBe('not now')
    act(() => sockets.a.onclose?.({ code: 1006 }))
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    gives('a', { status: 'asking' }, [item])
    expect(reason()).toBe('not now')
    vi.mocked(lockLib.hasToken).mockReturnValue(false)
    await act(async () => { changed() })
    expect(screen.queryByText('Run it?')).toBeNull()
    vi.mocked(lockLib.hasToken).mockReturnValue(true)
    await act(async () => { changed() })
    gives('a', { status: 'asking' }, [item])
    expect(reason()).toBe('not now')
  })

  it('waits for a slow list, and does not say meanwhile that there is no chat', async () => {
    let answer = (_rows: ChatRow[]) => {}
    list.mockReturnValue(new Promise(resolve => { answer = resolve }))
    await show()
    await poll()
    await poll()
    expect(list).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('No chat is open.')).toBeNull()
    await act(async () => { answer([row('a')]) })
    expect(tab('Chat a')).toBeTruthy()
    await poll()
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('says why the list could not be read, and reads it again', async () => {
    list.mockRejectedValueOnce(new Error('Failed to fetch'))
    await show()
    expect(screen.getByRole('alert').textContent).toBe('Failed to fetch')
    expect(screen.queryByText('No chat is open.')).toBeNull()
    await poll()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('No chat is open.')).toBeTruthy()
  })

  it('finds chats started elsewhere, and stays on the tab in use', async () => {
    list.mockResolvedValue([row('a')])
    await show()
    list.mockResolvedValue([row('a'), row('b')])
    await poll()
    expect(tab('Chat a').getAttribute('aria-selected')).toBe('true')
    expect(tab('Chat b').getAttribute('aria-selected')).toBe('false')
  })

  it('shows a chat that was closed elsewhere as ended, and closes it without a question', async () => {
    list.mockResolvedValue([row('a')])
    await show()
    gives('a', { status: 'working' })
    list.mockResolvedValue([])
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    close.mockRejectedValue(new api.GoneError('There is no such chat.'))
    act(() => sockets.a.onclose?.({ code: 1013 }))
    await poll()
    expect(screen.getByText('This chat has ended.')).toBeTruthy()
    await closeTab('Chat a')
    expect(confirm).not.toHaveBeenCalled()
    expect(screen.queryByRole('tab')).toBeNull()
  })

  it('keeps each draft while another tab is shown, and through a lock', async () => {
    vi.spyOn(lockLib, 'hasToken').mockReturnValue(true)
    let changed = () => {}
    vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { changed = fn; return () => {} })
    list.mockResolvedValue([row('a'), row('b')])
    await show({ terminalLock: 'required' })
    gives('a')
    gives('b')
    fireEvent.click(tab('Chat a'))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'for a' } })
    fireEvent.click(tab('Chat b'))
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('')
    fireEvent.click(tab('Chat a'))
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('for a')

    vi.mocked(lockLib.hasToken).mockReturnValue(false)
    await act(async () => { changed() })
    expect(screen.queryByDisplayValue('for a')).toBeNull()
    vi.mocked(lockLib.hasToken).mockReturnValue(true)
    await act(async () => { changed() })
    gives('a')
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('for a')
  })
})

describe('a chat that is gone when the device is unlocked again', () => {
  const talk: ChatItem[] = [{ id: 'u', t: 'user', text: 'What was said', from: 'owner' }]
  let changed = () => {}
  const setLock = (locked: boolean) => act(async () => {
    vi.mocked(lockLib.hasToken).mockReturnValue(!locked)
    changed()
  })
  beforeEach(async () => {
    vi.spyOn(lockLib, 'hasToken').mockReturnValue(true)
    vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { changed = fn; return () => {} })
    list.mockResolvedValue([row('a')])
    await show({ terminalLock: 'required' })
    gives('a', { status: 'working', session_id: 's_1', queue: [{ id: 'm', text: 'Waiting words', held: false }] }, talk)
  })
  /** As a restart of Eyeball does it: the lock falls, and the chat is nowhere any more. */
  const restart = async () => {
    vi.mocked(api.chatTicket).mockImplementation(async id => {
      if (id === 'a') throw new api.GoneError('There is no such chat.')
      return id
    })
    list.mockResolvedValue([row('a', { title: null })])
    await setLock(true)
    list.mockResolvedValue([])
    await poll()
  }

  it('is not in the page while that is locked', async () => {
    await restart()
    expect(document.body.innerHTML).not.toMatch(/What was said|Waiting words|Chat a|Resume/)
  })

  it('shows its talk and what was not sent, and offers to go on', async () => {
    await restart()
    await setLock(false)
    expect(screen.getByText('What was said')).toBeTruthy()
    expect(screen.getByText('Waiting words')).toBeTruthy()
    expect(screen.getByText('This chat has ended.')).toBeTruthy()
    expect(tab('Chat a')).toBeTruthy()
    vi.mocked(api.openChat).mockResolvedValue({ ...row('n'), title: 'Chat n', queue: [], commands: [] })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Resume' })) })
    expect(api.openChat).toHaveBeenCalledWith('claude', { session_id: 's_1' })
    gives('n')
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('Waiting words')
    expect(screen.queryByText('What was said')).toBeNull()
  })

  it('goes with its tab', async () => {
    await restart()
    await setLock(false)
    await closeTab('Chat a')
    expect(confirm).toHaveBeenCalledWith('1 message has not been sent. Close it?')
    expect(screen.queryByText('What was said')).toBeNull()
  })

  it('gives way to what the server says of a chat that still runs', async () => {
    await setLock(true)
    await setLock(false)
    expect(screen.getByText('What was said')).toBeTruthy()  // until it is connected
    gives('a', {}, [{ id: 'v', t: 'user', text: 'Said meanwhile', from: 'owner' }])
    expect(screen.getByText('Said meanwhile')).toBeTruthy()
    expect(screen.queryByText('What was said')).toBeNull()
  })
})

describe('closing a tab', () => {
  const asks = async (over: Partial<ChatState>) => {
    list.mockResolvedValue([row('a')])
    const view = await show()
    gives('a', over)
    confirm.mockReturnValue(false)
    await closeTab('Chat a')
    expect(close).not.toHaveBeenCalled()
    view.unmount()
    return confirm.mock.lastCall?.[0]
  }

  it('asks first while Claude works, and ends the chat on a yes', async () => {
    expect(await asks({ status: 'working' })).toBe('Claude is still working. End it?')
    confirm.mockReturnValue(true)
    list.mockResolvedValue([row('a'), row('b')])
    await show()
    gives('a', { status: 'working' })
    await closeTab('Chat a')
    expect(close).toHaveBeenCalledWith('a')
    expect(screen.getAllByRole('tab')).toHaveLength(1)
    await poll()  // a list from before the end does not bring it back
    expect(screen.getAllByRole('tab')).toHaveLength(1)
  })

  it('names all that would be lost', async () => {
    const queue = [{ id: '1', text: 'x', held: false }, { id: '2', text: 'y', held: false }]
    expect(await asks({ queue })).toBe('2 messages have not been sent. End it?')
    expect(await asks({ queue: queue.slice(1) })).toBe('1 message has not been sent. End it?')
    expect(await asks({ status: 'working', queue: queue.slice(1) }))
      .toBe('Claude is still working. 1 message has not been sent. End it?')
    expect(await asks({ status: 'asking' })).toBe('Claude is waiting for your answer. End it?')
    expect(await asks({ background: [{ id: 't', text: 'npm run dev' }, { id: 'u', text: 'a helper' }] }))
      .toBe('Still running in the background: npm run dev, a helper. End it?')
    expect(await asks({ handoffs: [{ id: 'h', text: 'eas login' }, { id: 'i', text: 'sudo \u202etrue' }] }))
      .toBe('Claude would not hear how these commands end: eas login, sudo \\u202etrue. End it?')
  })

  it('asks too when something is written that was not sent', async () => {
    const asked = async (over: Partial<ChatState>) => {
      list.mockResolvedValue([row('a')])
      const view = await show()
      gives('a', over)
      confirm.mockReturnValue(false)
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'half a thought' } })
      await closeTab('Chat a')
      expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toBe('half a thought')
      view.unmount()
      return confirm.mock.lastCall?.[0]
    }
    const queue = [{ id: '1', text: 'x', held: false }, { id: '2', text: 'y', held: false }]
    expect(await asked({})).toBe('Your message has not been sent. End it?')
    expect(await asked({ status: 'working' })).toBe('Claude is still working. Your message has not been sent. End it?')
    expect(await asked({ queue })).toBe('2 messages and the one you are writing have not been sent. End it?')
    expect(await asked({ queue: queue.slice(1) })).toBe('1 message and the one you are writing have not been sent. End it?')
    expect(close).not.toHaveBeenCalled()
  })

  it('asks before the words go that an ended chat did not take', async () => {
    const queue = [{ id: '1', text: 'x', held: false }]
    expect(await asks({ status: 'ended', queue })).toBe('1 message has not been sent. Close it?')
    list.mockResolvedValue([row('a')])
    const view = await show()
    gives('a')
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'half a thought' } })
    gives('a', { status: 'ended' })
    await closeTab('Chat a')
    expect(confirm.mock.lastCall?.[0]).toBe('Your message has not been sent. Close it?')
    expect(screen.getByText('half a thought')).toBeTruthy()
    view.unmount()
  })

  it('does not ask for an idle or an ended chat', async () => {
    list.mockResolvedValue([row('a'), row('b')])
    await show()
    gives('a')
    gives('b', { status: 'ended' })
    await closeTab('Chat a')
    await closeTab('Chat b')
    expect(confirm).not.toHaveBeenCalled()
    expect(close).toHaveBeenCalledTimes(2)
    expect(screen.getByText('No chat is open.')).toBeTruthy()
  })

  it('keeps the tab and says why when it could not be ended', async () => {
    list.mockResolvedValue([row('a')])
    close.mockRejectedValue(new Error('Claude could not be ended. Try again.'))
    await show()
    gives('a')
    await closeTab('Chat a')
    expect(screen.getByRole('alert').textContent).toBe('Claude could not be ended. Try again.')
    expect(tab('Chat a')).toBeTruthy()
  })
})

describe('on a locked device', () => {
  it('asks for the terminal password, names no chat and opens no socket', async () => {
    list.mockResolvedValue([row('a', { title: null, status: 'asking' })])
    await show({ terminalLock: 'required' })
    expect(screen.getByLabelText('terminal password')).toBeTruthy()
    expect(tab(/^Claude/)).toBeTruthy()
    expect(within(tab(/^Claude/)).getByRole('img', { name: 'waits for your answer' })).toBeTruthy()
    expect(api.chatTicket).not.toHaveBeenCalled()
  })

  it('takes the chat and its title off the screen when the lock falls', async () => {
    vi.spyOn(lockLib, 'hasToken').mockReturnValue(true)
    let changed = () => {}
    vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { changed = fn; return () => {} })
    list.mockResolvedValue([row('a')])
    await show({ terminalLock: 'required' })
    gives('a')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    list.mockReturnValue(new Promise(() => {}))
    vi.mocked(lockLib.hasToken).mockReturnValue(false)
    await act(async () => { changed() })
    expect(screen.queryByText('Chat a')).toBeNull()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByLabelText('terminal password')).toBeTruthy()
  })

  it('says how to set a password when the computer has none', async () => {
    await show({ terminalLock: 'no_password' })
    expect(screen.getByText(/eyeball terminal-password/)).toBeTruthy()
  })
})

describe('a chat started from the dock', () => {
  const chat = (id: string): ChatState => ({ ...row(id), title: `Chat ${id}`, background: [], handoffs: [], queue: [], commands: [] })

  it('has its tab at once and is the one shown, also before the list has it', async () => {
    list.mockResolvedValue([row('a'), row('b')])
    const onShown = vi.fn()
    const view = await show()
    fireEvent.click(tab('Chat a'))
    view.rerender(<ChatPanel agent={api.CLAUDE} started={chat('c')} onShown={onShown} />)
    await act(async () => {})
    expect(tab('Chat c').getAttribute('aria-selected')).toBe('true')
    expect(onShown).toHaveBeenCalledTimes(1)
  })

  it('is the one shown when the window opens for it, though a later one runs', async () => {
    list.mockResolvedValue([row('a'), row('b')])
    await show({ started: chat('a') })
    expect(tab('Chat a').getAttribute('aria-selected')).toBe('true')
    expect(screen.getAllByRole('tab')).toHaveLength(2)
  })
})

describe('the field of a chat started from the dock', () => {
  const chat = (id: string): ChatState => ({ ...row(id), title: `Chat ${id}`, background: [], handoffs: [], queue: [], commands: [] })
  const inDock = () => {
    const dock = document.body.appendChild(document.createElement('div'))
    dock.className = 'dock'
    const chip = dock.appendChild(document.createElement('button'))
    chip.focus()
    return chip
  }
  const inWindow = () => document.activeElement?.closest('.chat-panel') !== null
  const inField = () => document.activeElement?.getAttribute('aria-label') === 'Write to Claude'
  afterEach(() => { document.querySelectorAll('.dock').forEach(dock => dock.remove()) })

  it('is ready to write in, and no key reaches the dashboard before that', async () => {
    inDock()
    await show({ started: chat('a') })
    expect(inWindow()).toBe(true)
    gives('a')
    expect(inField()).toBe(true)
  })

  it('is ready too where that chat was shown already', async () => {
    list.mockResolvedValue([row('a')])
    const view = await show()
    gives('a')
    expect(inField()).toBe(false)
    inDock()
    view.rerender(<ChatPanel agent={api.CLAUDE} started={chat('a')} />)
    await act(async () => {})
    expect(inField()).toBe(true)
  })

  it('gets the focus from the field of the chat it takes the place of', async () => {
    list.mockResolvedValue([row('a')])
    const view = await show()
    gives('a')
    const field = screen.getByRole('textbox', { name: 'Write to Claude' })
    field.focus()
    view.rerender(<ChatPanel agent={api.CLAUDE} started={chat('b')} />)
    await act(async () => {})
    expect(document.activeElement).toBe(document.querySelector('.chat-panel'))
    gives('b')
    expect(inField()).toBe(true)
    expect(document.activeElement).not.toBe(field)
  })

  it('leaves the focus where it is in a chat that was shown already', async () => {
    list.mockResolvedValue([row('a')])
    const view = await show()
    gives('a')
    const field = screen.getByRole('textbox', { name: 'Write to Claude' })
    field.focus()
    const moved = vi.fn()
    field.addEventListener('blur', moved)
    view.rerender(<ChatPanel agent={api.CLAUDE} started={chat('a')} />)
    await act(async () => {})
    expect(document.activeElement).toBe(field)
    expect(moved).not.toHaveBeenCalled()
  })

  it('does not take the focus from where the owner has gone meanwhile', async () => {
    const elsewhere = document.body.appendChild(document.createElement('input'))
    elsewhere.focus()
    await show({ started: chat('a') })
    gives('a')
    expect(document.activeElement).toBe(elsewhere)
    elsewhere.remove()
  })
})

describe('a chat that goes on elsewhere', () => {
  const click = (name: string) => act(async () => {
    const button = screen.getByRole('button', { name })
    button.focus()
    fireEvent.click(button)
  })
  const over = (over: Partial<ChatState> = {}): ChatState => ({ ...row('n'), title: 'Chat n', background: [], handoffs: [], queue: [], commands: [], ...over })
  const note: ChatItem = { id: 'n1', t: 'note', text: 'Claude ended by itself.', offer: 'resume' }

  it('closes its tab once it is in a terminal, and shows that', async () => {
    vi.mocked(api.toTerminal).mockReset().mockResolvedValue('term_1')
    list.mockResolvedValue([row('a'), row('b')])
    const onTerminal = vi.fn()
    await show({ onTerminal })
    gives('b', { session_id: 's' })
    await click('Open in terminal')
    expect(onTerminal.mock.calls).toEqual([['term_1']])
    await poll()  // a list from before may still name it
    expect(screen.getAllByRole('tab').map(each => each.textContent)).toEqual(['Chat a'])
    expect(close).not.toHaveBeenCalled()
    // The next letter typed is none of the dashboard's shortcuts.
    expect(document.activeElement?.closest('.chat-panel')).toBeTruthy()
  })

  it('has its new chat in the same place after Resume, with all that was not sent', async () => {
    vi.mocked(api.openChat).mockReset().mockResolvedValue(over())
    list.mockResolvedValue([row('a'), row('b')])
    await show()
    fireEvent.click(tab('Chat a'))
    gives('a', { session_id: 's' })
    fireEvent.change(screen.getByLabelText('Write to Claude'), { target: { value: 'half' } })
    gives('a', { session_id: 's', status: 'ended', queue: [{ id: 'm', text: 'waited', held: true }] }, [note])
    await click('Resume')
    expect(screen.getAllByRole('tab').map(each => each.textContent)).toEqual(['Chat n', 'Chat b'])
    expect(tab('Chat n').getAttribute('aria-selected')).toBe('true')
    gives('n')
    expect(screen.getByLabelText<HTMLTextAreaElement>('Write to Claude').value).toBe('waited\n\nhalf')
    expect(close.mock.calls).toEqual([['a']])
    await poll()
    expect(screen.queryByRole('tab', { name: 'Chat a' })).toBeNull()
    expect(document.activeElement?.closest('.chat-panel')).toBeTruthy()
  })

  it('leads to the tab that has the session, also if the list has not named it yet', async () => {
    vi.mocked(api.toTerminal).mockReset().mockRejectedValue(new api.NeedsError('there', 'chat', { chat_id: 'c' }))
    list.mockResolvedValue([row('a')])
    await show()
    gives('a', { session_id: 's', status: 'ended' }, [note])
    list.mockResolvedValue([row('a'), row('c')])
    await click('Open in terminal')
    expect(tab('Chat c').getAttribute('aria-selected')).toBe('true')
    expect(screen.getAllByRole('tab')).toHaveLength(2)
    // Not in the view that is hidden now, from where the page would get it.
    expect(document.activeElement).toBe(document.querySelector('.chat-panel'))
  })
})

describe('a recording', () => {
  const speak = vi.mocked(api.speak)
  let answers: { resolve: (words: string) => void; reject: (error: Error) => void }[]
  let holds: boolean
  let changed: () => void
  const setLock = (locked: boolean) => act(async () => { holds = !locked; changed() })
  const note: ChatItem = { id: 'n1', t: 'note', text: 'Claude ended by itself.', offer: 'resume' }
  const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
  const click = (name: string) => act(async () => { fireEvent.click(button(name)) })
  const record = () => click('record a voice message')
  const stop = () => click('stop recording')
  const field = () => screen.getByLabelText<HTMLTextAreaElement>('Write to Claude')
  const answer = (words: string) => act(async () => answers.shift()!.resolve(words))
  const refuse = (error: Error) => act(async () => answers.shift()!.reject(error))
  const begin = async () => {
    list.mockResolvedValue([row('a'), row('b')])
    await show({ voice: true, terminalLock: 'required' })
    fireEvent.click(tab('Chat a'))
    gives('a', { session_id: 's' })
    fireEvent.change(field(), { target: { value: 'half' } })
    await record()
  }

  beforeEach(() => {
    answers = []
    holds = true
    speak.mockReset().mockImplementation(() => new Promise((resolve, reject) => { answers.push({ resolve, reject }) }))
    vi.spyOn(lockLib, 'hasToken').mockImplementation(() => holds)
    const listeners = new Set<() => void>()
    changed = () => listeners.forEach(fn => fn())
    vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { listeners.add(fn); return () => { listeners.delete(fn) } })
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
    Object.defineProperty(navigator, 'mediaDevices', {
      value: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) }, configurable: true,
    })
    vi.stubGlobal('MediaRecorder', class {
      mimeType = 'audio/webm'
      ondataavailable?: (event: { data: Blob }) => void
      onstop?: () => void
      start() {}
      stop() {
        this.ondataavailable?.({ data: new Blob(['clip']) })
        this.onstop?.()
      }
    })
  })

  it('holds back a move until its words are there', async () => {
    await begin()
    expect(button('Open in terminal').disabled).toBe(true)
    await stop()
    expect(button('Open in terminal').disabled).toBe(true)
    await answer('words')
    expect(field().value).toBe('half words')
    expect(button('Open in terminal').disabled).toBe(false)
  })

  it('is named before its tab is closed, also when only its words are missing', async () => {
    confirm.mockReturnValue(false)
    await begin()
    fireEvent.change(field(), { target: { value: '' } })
    await closeTab('Chat a')
    await stop()
    await closeTab('Chat a')
    gives('a', { status: 'ended' }, [note])
    await closeTab('Chat a')
    expect(confirm.mock.calls.map(call => call[0])).toEqual([
      'Your recording is not in the field yet. End it?', 'Your recording is not in the field yet. End it?',
      'Your recording is not in the field yet. Close it?',
    ])
    expect(close).not.toHaveBeenCalled()
    await answer('words')
  })

  it.each(['while recording', 'while its words are awaited'])('survives a lock %s, for the chat it was made in', async when => {
    await begin()
    if (when !== 'while recording') await stop()
    await setLock(true)
    await refuse(new lockLib.LockedError())
    expect(screen.getByText('Your recording is kept. Its words come into the chat after you unlock.')).toBeTruthy()
    expect(speak).toHaveBeenCalledTimes(1)
    await setLock(false)
    expect(speak).toHaveBeenCalledTimes(2)
    expect(speak.mock.calls[1]).toEqual(['a', speak.mock.calls[0][1]])
    gives('a', { session_id: 's' })
    expect(button('Open in terminal').disabled).toBe(true)
    await answer('words')
    expect(field().value).toBe('half words')
    expect(button('Open in terminal').disabled).toBe(false)
  })

  it('is kept through a second lock, and lost only with a reason', async () => {
    await begin()
    await stop()
    await setLock(true)
    await refuse(new lockLib.LockedError())
    await setLock(false)
    await setLock(true)
    await refuse(new lockLib.LockedError())
    await setLock(false)
    expect(speak).toHaveBeenCalledTimes(3)
    gives('a', { session_id: 's' })
    await refuse(new Error('transcribe is not running'))
    expect(screen.getByRole('alert').textContent).toBe('Your recording was lost: transcribe is not running')
    expect(field().value).toBe('half')
    await record()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it.each(['while recording', 'while its words are awaited'])('goes to the unsent words when the chat ends %s', async when => {
    await begin()
    if (when !== 'while recording') await stop()
    gives('a', { session_id: 's', status: 'ended' }, [note])
    // Resumed now, the new chat would not get them.
    expect([button('Resume').disabled, button('Open in terminal').disabled]).toEqual([true, true])
    await answer('words')
    expect(screen.getByText('Not sent').parentElement!.textContent).toContain('half words')
    expect([button('Resume').disabled, button('Open in terminal').disabled]).toEqual([false, false])
  })

  it('is said to be lost when an ended chat gets no words', async () => {
    await begin()
    await stop()
    gives('a', { session_id: 's', status: 'ended' }, [note])
    await refuse(new api.GoneError('There is no such chat.'))
    expect(screen.getByRole('alert').textContent).toBe('Your recording was lost: There is no such chat.')
  })
})
