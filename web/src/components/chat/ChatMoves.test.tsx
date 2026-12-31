import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatItem, ChatState } from '../../lib/chatApi'
import { NO_DRAFT } from '../../lib/chatDraft'
import type { ChatViewState } from '../../lib/chatState'
import * as terminal from '../../lib/terminal'
import type { Speech } from '../../lib/useSpeech'
import { ChatView } from './ChatView'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), chatTicket: vi.fn(), openChatSocket: vi.fn(), toTerminal: vi.fn(), openChat: vi.fn(),
}))
vi.mock('../../lib/terminal', async original => ({ ...(await original<typeof terminal>()), openSessionWith: vi.fn() }))
const toTerminal = vi.mocked(api.toTerminal)
const openChat = vi.mocked(api.openChat)
const openSessionWith = vi.mocked(terminal.openSessionWith)

const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', session_id: 's_1', title: '', branch: null, status: 'idle', mode: 'default', modes: [], model: null,
  models: [], commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
})
const note = (text: string, offer: 'sign_in' | 'resume' | 'terminal' | null): ChatItem => ({ id: text, t: 'note', text, offer })
const needs = (what: api.Needs, details: Record<string, unknown> = {}) => new api.NeedsError('The server says so.', what, details)

let socket: { onmessage?: (event: { data: string }) => void; onclose?: (event: { code: number }) => void; close(): void }
const gives = (over: Partial<ChatState> = {}, items: ChatItem[] = []) => act(() => socket.onmessage?.({
  data: JSON.stringify({ f: 'snapshot', state: state(over), items, earlier: false }),
}))
const onTerminal = vi.fn()
const onChat = vi.fn()
const onMoved = vi.fn()
const onResumed = vi.fn()

let write: (text: string) => void
let views: Map<string, ChatViewState>
const UPLOADS = { pick: () => {}, attach: () => {}, again: () => {}, remove: () => {}, lost: () => {}, known: () => false }
const SPEECH = { busy: false, lost: null, onBusy: () => {}, onKeep: () => {}, onLost: () => {} }
function Held({ text, speech = SPEECH, agent = api.CLAUDE }: { text: string; speech?: Speech; agent?: api.ChatAgent }) {
  const [draft, setDraft] = useState({ ...NO_DRAFT, text })
  write = words => setDraft(now => ({ ...now, text: words }))
  return (
    <ChatView
      agent={agent} id="c_1" views={views} draft={draft} onDraft={(_, change) => setDraft(change)} hidden={false} onLive={() => {}} voice={false} speech={speech} uploads={UPLOADS}
      terminalLock="none" onTerminal={onTerminal} onChat={onChat} onMoved={onMoved} onResumed={onResumed}
    />
  )
}
const show = async (over: Partial<ChatState> = {}, { text = '', items = [] as ChatItem[] } = {}) => {
  render(<Held text={text} />)
  await act(async () => {})
  gives(over, items)
}
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const click = (name: string) => act(async () => { button(name).focus(); fireEvent.click(button(name)) })
const yes = async (name: string) => { await act(async () => { await vi.advanceTimersByTimeAsync(600) }); await click(name) }
const question = () => screen.queryByRole('dialog')
const field = () => screen.getByLabelText<HTMLTextAreaElement>('Write to Claude')

beforeEach(() => {
  views = new Map()
  vi.useFakeTimers()
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  vi.mocked(api.chatTicket).mockReset().mockResolvedValue('t')
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(() => {
    socket = { close() {} }
    return socket as unknown as WebSocket
  })
  toTerminal.mockReset().mockResolvedValue('term_1')
  openChat.mockReset().mockResolvedValue(state({ id: 'c_2' }))
  openSessionWith.mockReset().mockResolvedValue({ id: 'term_2', typed: true })
  for (const each of [onTerminal, onChat, onMoved, onResumed]) each.mockReset()
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('moving a chat to a terminal', () => {
  it('needs no question if nothing is lost', async () => {
    await show()
    await click('Open in terminal')
    expect(toTerminal.mock.calls).toEqual([['c_1', {}]])
    expect(onMoved.mock.calls).toEqual([['c_1', 'term_1']])
  })

  it('names background work first, and ends it only after a yes', async () => {
    toTerminal.mockRejectedValueOnce(needs('end_background', { background: [{ id: 't', text: 'npm run dev\u202e' }], handoffs: [] }))
    await show({ background: [{ id: 't', text: 'npm run dev\u202e' }] })
    await click('Open in terminal')
    expect(question()!.textContent).toContain('npm run dev\\u202e')
    expect(document.activeElement).toBe(button('Stay'))
    expect(onMoved).not.toHaveBeenCalled()
    await yes('End and open')
    expect(toTerminal.mock.calls).toEqual([['c_1', {}], ['c_1', { end_background: true }]])
    expect(onMoved).toHaveBeenCalledTimes(1)
  })

  it('asks again when other background work has begun since', async () => {
    toTerminal.mockRejectedValueOnce(needs('end_background', { background: [{ id: 't', text: 'npm run dev' }], handoffs: [] }))
    await show()
    await click('Open in terminal')
    gives({ background: [{ id: 't', text: 'npm run dev' }, { id: 'u', text: 'npm test' }] })
    await yes('End and open')
    expect(toTerminal).toHaveBeenCalledTimes(1)
    expect(question()!.textContent).toContain('npm test')
    await yes('End and open')
    expect(toTerminal).toHaveBeenLastCalledWith('c_1', { end_background: true })
  })

  it('names commands whose end Claude would not hear of, and asks again for another', async () => {
    const [one, two] = [{ id: 'h_1', text: 'eas login\u202e' }, { id: 'h_2', text: 'sudo true' }]
    toTerminal.mockRejectedValueOnce(needs('end_background', { background: [], handoffs: [one] }))
    await show({ handoffs: [one] })
    await click('Open in terminal')
    expect(question()!.textContent).toContain('Claude would not hear how these commands end:')
    expect(question()!.textContent).toContain('eas login\\u202e')
    expect(question()!.textContent).not.toContain('in the background')
    gives({ handoffs: [one, two] })
    await yes('Open anyway')
    expect(toTerminal).toHaveBeenCalledTimes(1)
    expect(question()!.textContent).toContain('sudo true')
    await yes('Open anyway')
    expect(toTerminal).toHaveBeenLastCalledWith('c_1', { end_background: true })
  })

  it('names Codex where its session may be open elsewhere', async () => {
    toTerminal.mockRejectedValueOnce(needs('anyway', { where: 'elsewhere' }))
    render(<Held text="" agent={api.CODEX} />)
    await act(async () => {})
    gives({ agent: 'codex' })
    await click('Open in terminal')
    expect(question()!.textContent).toContain(
      'This Codex session seems to be open in another terminal or dashboard. Open it in a new terminal anyway?')
  })

  it('sends both yeses together, and none of them with the next attempt', async () => {
    toTerminal
      .mockRejectedValueOnce(needs('anyway', { where: 'elsewhere' }))
      .mockRejectedValueOnce(needs('end_background', { background: [{ id: 't', text: 'npm run dev' }], handoffs: [] }))
      .mockRejectedValueOnce(new Error('10 terminal sessions are already open.'))
    await show()
    await click('Open in terminal')
    expect(question()!.textContent).toContain(
      'This session seems to be open in another terminal or dashboard. Open it in a new terminal anyway?')
    await yes('Open anyway')
    await yes('End and open')
    expect(toTerminal.mock.calls.map(call => call[1])).toEqual([{}, { anyway: true }, { anyway: true, end_background: true }])
    expect(screen.getByRole('alert').textContent).toBe('10 terminal sessions are already open.')
    await click('Open in terminal')
    expect(toTerminal).toHaveBeenLastCalledWith('c_1', {})
  })

  it.each(['end_background', 'anyway'] as const)('names what came into the field while %s was asked', async asked => {
    toTerminal.mockRejectedValueOnce(needs(asked, { background: [], handoffs: [] }))
    await show()
    await click('Open in terminal')
    act(() => write('spoken meanwhile'))
    await yes(asked === 'anyway' ? 'Open anyway' : 'End and open')
    expect(toTerminal).toHaveBeenCalledTimes(1)
    expect(question()!.textContent).toContain('Your message has not been sent.')
    await yes('Go on')
    expect(toTerminal).toHaveBeenLastCalledWith('c_1', { [asked]: true })
  })

  it('names other unsent words again, but not those that were named', async () => {
    toTerminal.mockRejectedValueOnce(needs('anyway')).mockRejectedValueOnce(needs('end_background', { background: [], handoffs: [] }))
    await show({}, { text: 'half' })
    await click('Open in terminal')
    await yes('Go on')
    await yes('Open anyway')
    expect(toTerminal).toHaveBeenCalledTimes(2)
    gives({ queue: [{ id: 'm', text: 'from another window', held: true }] })
    await yes('End and open')
    expect(question()!.textContent).toContain('1 message and the one you are writing have not been sent.')
    await yes('Go on')
    expect(toTerminal).toHaveBeenLastCalledWith('c_1', { anyway: true, end_background: true })
  })

  it('names messages that were not sent, and keeps them for those who stay', async () => {
    await show({ queue: [{ id: 'm', text: 'later', held: true }] }, { text: 'half' })
    await click('Open in terminal')
    expect(question()!.textContent).toContain('1 message and the one you are writing have not been sent.')
    expect(toTerminal).not.toHaveBeenCalled()
    await click('Stay')
    expect(question()).toBeNull()
    expect(document.activeElement).toBe(button('Open in terminal'))
    expect(field().value).toBe('half')
    await click('Open in terminal')
    await yes('Go on')
    expect(toTerminal.mock.calls).toEqual([['c_1', {}]])
  })

  it('takes no writing meanwhile, and loses none when it fails', async () => {
    let fail = (_: Error) => {}
    toTerminal.mockReturnValueOnce(new Promise((_, reject) => { fail = reject }))
    await show({}, { text: 'half' })
    await click('Open in terminal')
    expect(field().closest('[inert]')).not.toBeNull()
    await yes('Go on')
    expect(field().closest('[inert]')).not.toBeNull()
    await act(async () => fail(new api.NoAnswerError()))
    expect(screen.getByRole('alert').textContent)
      .toBe('Eyeball did not answer. The chat may have moved: look in the Terminal window.')
    expect(field().closest('[inert]')).toBeNull()
    expect(field().value).toBe('half')
    expect(onMoved).not.toHaveBeenCalled()
  })

  it('stays with Escape, which goes no further', async () => {
    await show({}, { text: 'half' })
    await click('Open in terminal')
    const heard = vi.fn()
    window.addEventListener('keydown', heard)
    fireEvent.keyDown(button('Stay'), { key: 'Escape' })
    window.removeEventListener('keydown', heard)
    expect(question()).toBeNull()
    expect(heard).not.toHaveBeenCalled()
  })

  it('goes to where the session is open already', async () => {
    toTerminal.mockRejectedValueOnce(needs('terminal', { terminal_id: 'term_9' }))
      .mockRejectedValueOnce(needs('chat', { chat_id: 'c_9' }))
    await show()
    await click('Open in terminal')
    expect(onTerminal.mock.calls).toEqual([['term_9']])
    await click('Open in terminal')
    expect(onChat.mock.calls).toEqual([['c_9']])
    expect(onMoved).not.toHaveBeenCalled()
  })
})

describe('what a note offers', () => {
  const ended = { status: 'ended', reason: 'Claude ended by itself.' } as const
  const items = [note('Claude ended by itself.', 'resume')]

  it('resumes the session of an ended chat', async () => {
    await show(ended, { items })
    await click('Resume')
    expect(openChat.mock.calls).toEqual([['claude', { session_id: 's_1' }]])
    expect(onResumed.mock.calls).toEqual([['c_1', state({ id: 'c_2' })]])
  })

  it('resumes a chat that Eyeball no longer has, as after a restart', async () => {
    await show({ status: 'working' }, { items: [note('hello', null)] })
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    await act(async () => { socket.onclose?.({ code: 1006 }); await vi.advanceTimersByTimeAsync(1000) })
    expect(screen.getByRole('status', { name: 'Chat' }).textContent).toBe('This chat has ended.')
    await click('Resume')
    expect(openChat.mock.calls).toEqual([['claude', { session_id: 's_1' }]])
    expect(onResumed).toHaveBeenCalledTimes(1)
  })

  it('says why, and starts a new chat, where Eyeball no longer has one without a session, as after /clear', async () => {
    await show({ session_id: null }, { items: [note('Codex no longer knows what is above.', null)] })
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    await act(async () => { socket.onclose?.({ code: 1006 }); await vi.advanceTimersByTimeAsync(1000) })
    expect(screen.getByText('Eyeball was started anew, or the chat was closed elsewhere.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
    await click('New chat')
    expect(openChat.mock.calls).toEqual([['claude', {}]])
    expect(onResumed).toHaveBeenCalledTimes(1)
  })

  it('offers Resume once where a note offers it already', async () => {
    await show(ended, { items })
    vi.mocked(api.chatTicket).mockRejectedValue(new api.GoneError('There is no such chat.'))
    await act(async () => { socket.onclose?.({ code: 1006 }); await vi.advanceTimersByTimeAsync(1000) })
    expect(screen.getAllByRole('button', { name: 'Resume' })).toHaveLength(1)
  })

  it('starts anew where the ended chat had no session yet', async () => {
    await show({ ...ended, session_id: null }, { items })
    expect(screen.queryByRole('button', { name: 'Open in terminal' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
    await click('New chat')
    expect(openChat.mock.calls).toEqual([['claude', {}]])
  })

  it('asks what the menu asks: trust, and anyway', async () => {
    openChat.mockRejectedValueOnce(needs('trust', { starts: { hooks: ['command: echo hook'], servers: [], allows: [], changes: [], brings: [], missed: [], digest: 'd1' } }))
      .mockRejectedValueOnce(needs('anyway'))
    await show(ended, { items })
    await click('Resume')
    expect(question()!.textContent).toContain('echo hook')
    await yes('Trust this repo')
    await yes('Continue here')
    expect(openChat).toHaveBeenLastCalledWith('claude', { session_id: 's_1', trust: 'd1', anyway: true })
    expect(onResumed).toHaveBeenCalledTimes(1)
  })

  it('goes to the terminal that has the session, and says why it cannot be resumed', async () => {
    openChat.mockRejectedValueOnce(needs('terminal', { terminal_id: 'term_9' })).mockRejectedValueOnce(new Error('10 chats.'))
    await show(ended, { items })
    await click('Resume')
    expect(onTerminal.mock.calls).toEqual([['term_9']])
    await click('Resume')
    expect(screen.getByRole('alert').textContent).toBe('10 chats.')
    expect(onResumed).not.toHaveBeenCalled()
  })

  it('opens an ended chat in a terminal too, after naming what was not sent', async () => {
    await show(ended, { items, text: 'half' })
    await click('Open in terminal')
    expect(question()!.textContent).toContain('Your message has not been sent.')
    await yes('Go on')
    expect(onMoved.mock.calls).toEqual([['c_1', 'term_1']])
  })

  it('opens a terminal with claude to sign in', async () => {
    await show({}, { items: [note('Claude is not signed in.', 'sign_in')] })
    await click('Sign in from a terminal')
    expect(openSessionWith.mock.calls).toEqual([['claude']])
    expect(onTerminal.mock.calls).toEqual([['term_2']])
  })

  it('says so when claude was not started in that terminal, or none was opened', async () => {
    openSessionWith.mockResolvedValueOnce({ id: 'term_2', typed: false }).mockRejectedValueOnce(new Error('Too many.'))
    await show({}, { items: [note('Claude is not signed in.', 'sign_in')] })
    await click('Sign in from a terminal')
    expect(onTerminal.mock.calls).toEqual([['term_2']])
    expect(screen.getByRole('alert').textContent).toBe('A terminal is open, but Claude was not started in it. Type claude there.')
    await click('Sign in from a terminal')
    expect(screen.getByRole('alert').textContent).toBe('Too many.')
  })
})
