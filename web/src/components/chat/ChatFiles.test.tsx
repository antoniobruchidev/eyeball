import { act, createEvent, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatItem, ChatRow, ChatState, SentFile } from '../../lib/chatApi'
import * as lockLib from '../../lib/terminalLock'
import { ChatItems } from './ChatItems'
import { ChatPanel } from './ChatPanel'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), listChats: vi.fn(), closeChat: vi.fn(), chatTicket: vi.fn(), openChatSocket: vi.fn(),
  openChat: vi.fn(), sendMessage: vi.fn(), takeBack: vi.fn(), uploadFile: vi.fn(), removeFile: vi.fn(), toTerminal: vi.fn(),
}))
const upload = vi.mocked(api.uploadFile)
const send = vi.mocked(api.sendMessage)
const remove = vi.mocked(api.removeFile)

const row = (id: string, over: Partial<ChatRow> = {}): ChatRow => ({
  id, agent: 'claude', session_id: null, title: `Chat ${id}`, branch: null, status: 'idle', mode: null, modes: [], model: null,
  models: [], background: [], handoffs: [], reason: null, ...over,
})
const full = (id: string, over: Partial<ChatState> = {}): ChatState => ({
  ...row(id), title: `Chat ${id}`, background: [], handoffs: [], queue: [], commands: [], ...over,
})
let sockets: Record<string, { onmessage?: (event: { data: string }) => void; close(): void }>
const gives = (id: string, over: Partial<ChatState> = {}, items: ChatItem[] = []) => act(() => sockets[id].onmessage?.({
  data: JSON.stringify({ f: 'snapshot', items, earlier: false, state: full(id, over) }),
}))
const resumeNote: ChatItem = { id: 'n1', t: 'note', text: 'Claude ended by itself.', offer: 'resume' }

/** The uploads that were begun, in their order. */
let begun: { chat: string; file: File; progress: (bytes: number) => void; signal: AbortSignal; resolve: (file: SentFile) => void; reject: (error: Error) => void }[]
const arrives = (i: number, id = `f${i}`) => act(async () => begun[i].resolve({ id, name: begun[i].file.name, size: begun[i].file.size }))
const fails = (i: number, error: Error) => act(async () => begun[i].reject(error))

const file = (name: string, size = 3) => {
  const made = new File(['abc'], name)
  Object.defineProperty(made, 'size', { value: size })
  return made
}
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>('button', { name })
const click = (name: string | RegExp) => act(async () => { fireEvent.click(button(name)) })
const field = () => screen.getByLabelText<HTMLTextAreaElement>('Write to Claude')
const chips = () => screen.queryAllByRole('listitem').map(each => each.textContent)
const input = () => document.querySelector<HTMLInputElement>('input[type=file]')!
const choose = (...files: File[]) => act(async () => { fireEvent.change(input(), { target: { files } }) })
const pick = async (...files: File[]) => { await click('Attach files'); await choose(...files) }
const tab = (name: string) => screen.getByRole('tab', { name })

let holds: boolean
let changed: () => void
const setLock = (locked: boolean) => act(async () => { holds = !locked; changed() })
const confirm = vi.fn()

beforeEach(() => {
  sockets = {}
  begun = []
  holds = true
  vi.mocked(api.listChats).mockReset().mockResolvedValue([row('a'), row('b')])
  vi.mocked(api.closeChat).mockReset().mockResolvedValue(undefined)
  vi.mocked(api.chatTicket).mockReset().mockImplementation(async id => id)
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(id => {
    sockets[id] = { close() {} }
    return sockets[id] as unknown as WebSocket
  })
  upload.mockReset().mockImplementation((chat, file, progress, signal) => new Promise((resolve, reject) => {
    begun.push({ chat, file, progress, signal, resolve, reject })
  }))
  send.mockReset().mockResolvedValue('m_1')
  remove.mockReset().mockResolvedValue(undefined)
  vi.mocked(api.takeBack).mockReset()
  const listeners = new Set<() => void>()
  changed = () => listeners.forEach(fn => fn())
  vi.spyOn(lockLib, 'hasToken').mockImplementation(() => holds)
  vi.spyOn(lockLib, 'subscribe').mockImplementation(fn => { listeners.add(fn); return () => { listeners.delete(fn) } })
  confirm.mockReset().mockReturnValue(false)
  vi.stubGlobal('confirm', confirm)
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

const show = async () => {
  render(<ChatPanel agent={api.CLAUDE} terminalLock="required" />)
  await act(async () => {})
  fireEvent.click(tab('Chat a'))
  gives('a', { session_id: 's' })
}

describe('attaching', () => {
  it('uploads what is picked, and sends it with the text once it is there', async () => {
    await show()
    await pick(file('one.png', 2048), file('two.txt'))
    expect(begun.map(each => [each.chat, each.file.name])).toEqual([['a', 'one.png'], ['a', 'two.txt']])
    await act(async () => begun[0].progress(1024))
    expect(chips()[0]).toContain('one.png')
    expect(chips()[0]).toContain('2.0 KB')
    expect(chips()[0]).toContain('50%')
    expect(button('Send').disabled).toBe(true)
    expect(screen.getByText('You can send once the files have arrived.')).toBeTruthy()
    fireEvent.change(field(), { target: { value: 'look' } })
    fireEvent.keyDown(field(), { key: 'Enter' })
    expect(send).not.toHaveBeenCalled()
    await arrives(0)
    await arrives(1)
    await click('Send')
    expect(send.mock.calls).toEqual([['a', 'look', ['f0', 'f1']]])
    expect(chips()).toEqual([])
    expect(field().value).toBe('')
  })

  it('sends files without text', async () => {
    await show()
    await pick(file('one.png'))
    await arrives(0)
    await click('Send')
    expect(send.mock.calls).toEqual([['a', '', ['f0']]])
  })

  it('takes files that are pasted or dropped, but not the picture of a pasted table', async () => {
    await show()
    const paste = (types: string[]) => {
      const event = createEvent.paste(field(), { clipboardData: { files: [file('image.png')], types } })
      fireEvent(field(), event)
      return event.defaultPrevented
    }
    expect(paste(['text/plain', 'text/html', 'Files'])).toBe(false)
    expect(begun).toHaveLength(0)
    expect(paste(['text/html', 'Files'])).toBe(true)
    const view = field().closest('.chat-view')!
    const over = createEvent.dragOver(view, { dataTransfer: { types: ['Files'] } })
    fireEvent(view, over)
    expect(over.defaultPrevented).toBe(true)
    fireEvent.drop(view, { dataTransfer: { types: ['Files'], files: [file('dropped.txt'), file('src')], items: [
      { kind: 'file', webkitGetAsEntry: () => ({ isDirectory: false }) },
      { kind: 'file', webkitGetAsEntry: () => ({ isDirectory: true }) },
    ] } })
    await act(async () => {})
    expect(begun.map(each => each.file.name)).toEqual(['image.png', 'dropped.txt'])
    expect(screen.getByText('A folder cannot be attached.')).toBeTruthy()
  })

  it('a file dropped where no chat takes it does not take the dashboard away', async () => {
    await show()
    const event = createEvent.drop(screen.getByRole('tablist'), { dataTransfer: { types: ['Files'], files: [file('x')] } })
    fireEvent(screen.getByRole('tablist'), event)
    expect(event.defaultPrevented).toBe(true)
    expect(begun).toHaveLength(0)
  })

  it('uploads two at a time, so that the rest of the page is not held up', async () => {
    await show()
    await pick(file('1'), file('2'), file('3'))
    expect(begun).toHaveLength(2)
    await arrives(0)
    expect(begun).toHaveLength(3)
  })

  it('refuses what is too large at once, and leaves out more than ten', async () => {
    await show()
    await pick(file('film.mov', 51 * 1024 * 1024))
    expect(begun).toHaveLength(0)
    expect(chips()[0]).toContain('A file can have at most 50 MB.')
    expect(screen.queryByRole('button', { name: /Try again/ })).toBeNull()
    await click('Remove film.mov')
    await pick(...Array.from({ length: 12 }, (_, i) => file(`${i}`)))
    expect(chips()).toHaveLength(10)
    expect(screen.getByText('A message can have at most 10 files. 2 were left out.')).toBeTruthy()
  })

  it('removes a file, also one that is still coming', async () => {
    await show()
    await pick(file('one'), file('two'))
    await arrives(0)
    await click('Remove one')
    await click('Remove two')
    expect(remove.mock.calls).toEqual([['a', 'f0']])
    expect(begun[1].signal.aborted).toBe(true)
    await fails(1, new api.NoAnswerError())
    expect(chips()).toEqual([])
    expect(document.activeElement).toBe(field())
  })

  it('says why a file failed, and tries it again', async () => {
    await show()
    await pick(file('one'))
    await fails(0, new Error('The disk of the computer is full, so the file was not saved.'))
    expect(chips()[0]).toContain('The disk of the computer is full')
    expect(button('Send').disabled).toBe(true)
    await click('Try one again')
    await fails(1, new api.NoAnswerError())
    expect(chips()[0]).toContain('The connection broke off.')
    await click('Try one again')
    expect(begun[2].file).toBe(begun[0].file)
    await arrives(2)
    expect(button('Send').disabled).toBe(false)
  })

  it('marks what the server does not have any more', async () => {
    send.mockRejectedValueOnce(new api.NeedsError('Some files are gone.', 'files', { lost: ['f1'] }))
    await show()
    await pick(file('one'), file('two'))
    await arrives(0)
    await arrives(1)
    await click('Send')
    expect(screen.getByRole('alert').textContent).toBe('Some files are gone.')
    expect(chips()[0]).not.toContain('not on the computer')
    expect(chips()[1]).toContain('It is not on the computer any more.')
    await click('Try two again')
    await arrives(2)
    await click('Send')
    expect(send.mock.lastCall).toEqual(['a', '', ['f0', 'f2']])
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps files that were attached while the message was on its way', async () => {
    let sent = (_id: string) => {}
    await show()
    await pick(file('one'))
    await arrives(0)
    send.mockReturnValue(new Promise(resolve => { sent = resolve }))
    await click('Send')
    await pick(file('two'))
    await act(async () => sent('m_1'))
    expect(chips()).toHaveLength(1)
    expect(chips()[0]).toContain('two')
  })
})

describe('files that were not sent', () => {
  it('stay through another tab and a lock, which cuts off what is coming', async () => {
    await show()
    await pick(file('one'), file('two'), file('three'))
    await arrives(0)
    fireEvent.click(tab('Chat b'))
    fireEvent.click(tab('Chat a'))
    await setLock(true)
    expect(chips()).toEqual([])
    expect(begun.slice(1).map(each => each.signal.aborted)).toEqual([true, true])
    await setLock(false)
    gives('a', { session_id: 's' })
    expect(chips()).toHaveLength(3)
    expect(chips()[0]).not.toContain('lock')
    expect(chips()[1]).toContain('The lock cut it off.')
    expect(chips()[2]).toContain('The lock cut it off.')
    await click('Try two again')
    expect(begun).toHaveLength(4)
  })

  it('are kept when the picker gives them only after the lock fell', async () => {
    await show()
    await click('Attach files')
    await setLock(true)
    await choose(file('late'))
    expect(begun).toHaveLength(0)
    await setLock(false)
    gives('a', { session_id: 's' })
    expect(chips()[0]).toContain('late')
    await click('Try late again')
    expect(begun[0].chat).toBe('a')
  })

  it('are asked about before the chat is closed or moved', async () => {
    await show()
    await pick(file('one'))
    await arrives(0)
    await click('Close Chat a')
    expect(confirm.mock.calls).toEqual([['Your message has not been sent. End it?']])
    await click('Open in terminal')
    expect(screen.getByRole('dialog').textContent).toContain('Your message has not been sent.')
    expect(api.toTerminal).not.toHaveBeenCalled()
  })

  it('come back with a message that is taken back', async () => {
    const files = [{ id: 'f9', name: 'plan.pdf', size: 5 }]
    vi.mocked(api.takeBack).mockResolvedValue({ text: 'wait', files })
    await show()
    gives('a', { status: 'working', queue: [{ id: 'm_1', text: 'wait', held: false, files }] })
    expect(within(document.querySelector<HTMLElement>('.chat-queue')!).getByText('plan.pdf')).toBeTruthy()
    await click('Take back')
    gives('a')
    expect(chips()).toHaveLength(1)
    await click('Send')
    expect(send.mock.calls).toEqual([['a', 'wait', ['f9']]])
  })

  it('go with the chat after Resume: uploaded anew, since the new chat has none of them', async () => {
    vi.mocked(api.openChat).mockReset().mockResolvedValue(full('n'))
    await show()
    await pick(file('waited'), file('here'), file('coming'))
    await arrives(0)
    await click('Remove here')
    await arrives(1, 'late')
    const files = [{ id: 'f0', name: 'waited', size: 3 }, { id: 'other', name: 'from the phone', size: 3 }]
    // The message with the first one waits now.
    await arrives(2)
    await click('Send')
    gives('a', { session_id: 's', status: 'ended', queue: [{ id: 'm', text: 'x', held: true, files }] }, [resumeNote])
    expect(screen.getByText('Not sent').parentElement!.textContent).toContain('from the phone')
    await click('Resume')
    gives('n')
    expect(begun.slice(3).map(each => [each.chat, each.file.name])).toEqual([['n', 'waited']])
    expect(chips()).toHaveLength(2)
    expect(chips()[1]).toContain('Attach it again')
    await arrives(3, 'new')
    await click('Remove from the phone')
    await click('Send')
    expect(send.mock.lastCall).toEqual(['n', 'x', ['new']])
  })
})

describe('a message with files', () => {
  it('lists them by name, with what hides in one written out', () => {
    const { container } = render(<ChatItems agent={api.CLAUDE} showQuestion={() => null} items={[
      { id: '1', t: 'user', text: '', from: 'owner', files: [{ name: 'a\u202eb.png' }, { name: 'c.txt' }] },
    ]} />)
    expect(screen.getAllByRole('listitem').map(each => each.textContent)).toEqual(['a\\u202eb.png', 'c.txt'])
    expect(container.querySelector('.chat-text')).toBeNull()
  })
})
