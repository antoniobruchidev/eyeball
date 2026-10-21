import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TerminalPanel } from './TerminalPanel'
import * as terminalLib from '../lib/terminal'
import type { TerminalSession } from '../types'

// What the mocked xterm last wrote and the keystroke handler it was given,
// so a test can type into it and read what the panel printed.
const xterm = vi.hoisted(() => ({
  written: [] as string[],
  onData: null as ((data: string) => void) | null,
}))

// xterm needs a real layout engine, so it is stubbed; the panel's own
// decision about the mic button is what is under test. An active session is
// needed for the tab bar to render at all.
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    options: Record<string, unknown> = {}
    cols = 80
    rows = 24
    loadAddon() {}
    open() {}
    write(chunk: unknown) { if (typeof chunk === 'string') xterm.written.push(chunk) }
    reset() {}
    focus() {}
    dispose() {}
    onData(handler: (data: string) => void) { xterm.onData = handler; return { dispose() {} } }
    onResize() { return { dispose() {} } }
    attachCustomKeyEventHandler() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))
vi.mock('./VoiceButton', () => ({ VoiceButton: () => <button>mic</button> }))
vi.mock('../lib/terminal', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/terminal')>()),
  listSessions: vi.fn(),
  ticketFor: vi.fn().mockResolvedValue('t'),
  openSocket: vi.fn(),
}))

vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })

describe('TerminalPanel voice button', () => {
  beforeEach(() => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([
      { id: 's1', created_at: '2026-10-21T10:00:00Z', exited: false, exit_status: null, clients: 0 },
    ])
  })

  it('renders no mic button without voice', async () => {
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText(/s1/)
    expect(screen.queryByText('mic')).toBeNull()
  })

  it('renders the mic button with voice', async () => {
    render(<TerminalPanel fontSize={14} voice refreshTick={0} />)
    expect(await screen.findByText('mic')).toBeTruthy()
  })
})

function row(over: Partial<TerminalSession> & { id: string }): TerminalSession {
  return {
    created_at: `2026-10-21T10:00:${over.id.slice(-2).padStart(2, '0')}Z`,
    exited: false, exit_status: null, clients: 0, kept: false, handoff: null, ...over,
  }
}
const handoffRow = (id: string, over: Partial<TerminalSession> = {}) => row({
  id, kept: true,
  handoff: { id: `h_${id}`, command: 'eas login', reason: 'r', state: 'waiting', outcome: null, exit_status: null },
  ...over,
})
const finishedRow = (id: string) => handoffRow(id, {
  exited: true, exit_status: 1,
  handoff: { id: `h_${id}`, command: 'eas login', reason: 'r', state: 'finished', outcome: 'exit', exit_status: 1 },
})

type FakeSocket = {
  close: () => void; send: ReturnType<typeof vi.fn>; readyState: number
  onmessage: ((e: unknown) => void) | null
}
let sockets: FakeSocket[]

beforeEach(() => {
  xterm.written = []
  xterm.onData = null
  sockets = []
  vi.mocked(terminalLib.openSocket).mockImplementation(() => {
    const socket: FakeSocket = { close() {}, send: vi.fn(), readyState: 1, onmessage: null }
    sockets.push(socket)
    return socket as unknown as WebSocket
  })
})

describe('TerminalPanel handoff tabs', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  })

  it('on mount prefers a waiting handoff tab over a later plain shell', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([
      handoffRow('h01', { exited: false }), row({ id: 's99' }),
    ])
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    const tab = await screen.findByText('eas login')
    await waitFor(() => expect(tab.closest('button')?.className).toContain('is-active'))
  })

  it('opens and focuses a handoff tab that appears', async () => {
    const list = vi.mocked(terminalLib.listSessions)
    list.mockResolvedValue([row({ id: 's1' })])
    const { rerender } = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('s1')
    list.mockResolvedValue([row({ id: 's1' }), handoffRow('h2')])
    rerender(<TerminalPanel fontSize={14} refreshTick={1} />)
    const tab = await screen.findByText('eas login')
    await waitFor(() => expect(tab.closest('button')?.className).toContain('is-active'))
    expect(screen.getByText('waiting')).toBeTruthy()
  })

  it('drops a tab that vanished from the listing and moves to the last visible one', async () => {
    const list = vi.mocked(terminalLib.listSessions)
    list.mockResolvedValue([row({ id: 's1' }), row({ id: 's2' })])
    const { rerender } = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('s2')
    list.mockResolvedValue([row({ id: 's1' })])
    rerender(<TerminalPanel fontSize={14} refreshTick={1} />)
    await waitFor(() => expect(screen.queryByText('s2')).toBeNull())
    expect(screen.getByText('s1').closest('button')?.className).toContain('is-active')
  })

  it('a finished tab sends no input and prints its marker once', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([finishedRow('h3'), row({ id: 's9' })])
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    fireEvent.click((await screen.findByText('failed')).closest('button')!)
    await waitFor(() => expect(sockets.length).toBe(2))
    act(() => sockets[1].onmessage?.({ data: JSON.stringify({ exit: { status: 1 } }) }))
    await waitFor(() => expect(xterm.written.join('')).toContain('[finished: exit 1]'))
    xterm.onData?.('ls\r')
    expect(sockets[1].send).not.toHaveBeenCalled()
    expect(xterm.written.filter(w => w.includes('[finished')).length).toBe(1)
  })

  it('the key bar sends nothing on a finished tab', async () => {
    vi.stubGlobal('innerWidth', 500)
    vi.mocked(terminalLib.listSessions).mockResolvedValue([finishedRow('h6'), row({ id: 's7' })])
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    fireEvent.click((await screen.findByText('failed')).closest('button')!)
    await waitFor(() => expect(sockets.length).toBe(2))
    fireEvent.click(screen.getByText('^C'))
    fireEvent.click(screen.getByText('esc'))
    expect(sockets[1].send).not.toHaveBeenCalled()
  })

  it('a waiting handoff tab takes input as usual', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([handoffRow('h4')])
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await waitFor(() => expect(sockets.length).toBe(1))
    xterm.onData?.('\r')
    expect(sockets[0].send).toHaveBeenCalled()
  })

  it('the voice button is hidden on a finished tab', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([finishedRow('h5'), row({ id: 's8' })])
    render(<TerminalPanel fontSize={14} voice refreshTick={0} />)
    expect(await screen.findByText('mic')).toBeTruthy()
    fireEvent.click((await screen.findByText('failed')).closest('button')!)
    await waitFor(() => expect(screen.queryByText('mic')).toBeNull())
    expect(screen.queryByText('mic')).toBeNull()
  })

  it('ten tabs fit: the bar scrolls and the + button stays outside the scroll area', async () => {
    const ten = Array.from({ length: 10 }, (_, i) => row({ id: `t${i}`.padEnd(6, 'x') }))
    vi.mocked(terminalLib.listSessions).mockResolvedValue(ten)
    const { container } = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('t9xxxx')
    const scroller = container.querySelector('.terminal-tabs')!
    expect(scroller.querySelectorAll('.terminal-tab').length).toBe(10)
    const plus = screen.getByText('+')
    expect(scroller.contains(plus)).toBe(false)
    expect(container.querySelector('.terminal-bar')!.contains(plus)).toBe(true)
  })
})
