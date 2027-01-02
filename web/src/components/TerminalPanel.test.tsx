import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TerminalPanel } from './TerminalPanel'
import * as terminalLib from '../lib/terminal'
import type { TerminalSession } from '../types'
import * as lockLib from '../lib/terminalLock'

// What the mocked xterm last wrote and the keystroke handler it was given,
// so a test can type into it and read what the panel printed.
const xterm = vi.hoisted(() => ({
  written: [] as string[],
  onData: null as ((data: string) => void) | null,
  options: null as Record<string, unknown> | null,
  osc52: null as ((data: string) => boolean) | null,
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
    constructor(options: Record<string, unknown>) { this.options = options; xterm.options = options }
    parser = {
      registerOscHandler(_code: number, handler: (data: string) => boolean) {
        xterm.osc52 = handler
        return { dispose() {} }
      },
    }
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

describe('TerminalPanel lock', () => {
  const unlockWith = async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ token: 'tok', expires_in: 600 }), { status: 200 })))
    await lockLib.unlock('correct horse')
  }
  afterEach(() => {
    lockLib.lock()
    vi.unstubAllGlobals()
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
  })

  it('required with no token shows the prompt and opens no socket', async () => {
    vi.mocked(terminalLib.listSessions).mockClear()
    vi.mocked(terminalLib.ticketFor).mockClear()
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    expect(await screen.findByLabelText('terminal password')).toBeTruthy()
    expect(terminalLib.listSessions).not.toHaveBeenCalled()
    expect(terminalLib.ticketFor).not.toHaveBeenCalled()
    expect(sockets.length).toBe(0)
  })

  it('no_password shows the host message, with no field', async () => {
    render(<TerminalPanel fontSize={14} terminalLock="no_password" refreshTick={0} />)
    expect((await screen.findByRole('alert')).textContent).toContain('eyeball terminal-password')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('close 4002 shows Locked with the prompt, not Reattach and not ended', async () => {
    await unlockWith()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    let socket: { onclose?: (e: { code: number }) => void } = {}
    vi.mocked(terminalLib.openSocket).mockImplementation(() => {
      socket = { close() {}, send: vi.fn(), readyState: 1 } as never
      return socket as unknown as WebSocket
    })
    vi.mocked(terminalLib.openSocket).mockClear()
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await waitFor(() => expect(terminalLib.openSocket).toHaveBeenCalled())
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
    act(() => socket.onclose?.({ code: 4002 }))
    expect(await screen.findByLabelText('terminal password')).toBeTruthy()
    expect(screen.getByText(/^Locked/)).toBeTruthy()
    expect(screen.queryByText('Reattach')).toBeNull()
    expect(xterm.written.join('')).not.toContain('disconnected')
    expect(lockLib.hasToken()).toBe(false)
  })

  it('hides what the shell said while it is locked', async () => {
    await unlockWith()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    const { container } = render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await screen.findByText('s1')
    const shell = container.querySelector('.terminal-clip') as HTMLElement
    expect(shell.style.visibility).toBe('')
    act(() => lockLib.lock())
    expect(shell.style.visibility).toBe('hidden')
    await act(unlockWith)
    expect(shell.style.visibility).toBe('')
  })

  it('comes back when the password is typed elsewhere on the page', async () => {
    await unlockWith()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    vi.mocked(terminalLib.openSocket).mockClear()
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await waitFor(() => expect(terminalLib.openSocket).toHaveBeenCalledTimes(1))
    act(() => lockLib.lock())
    await screen.findByLabelText('terminal password')
    await act(unlockWith)
    await waitFor(() => expect(terminalLib.openSocket).toHaveBeenCalledTimes(2))
  })

  it('none behaves as before: no prompt', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    vi.mocked(terminalLib.openSocket).mockClear()
    render(<TerminalPanel fontSize={14} terminalLock="none" refreshTick={0} />)
    await waitFor(() => expect(terminalLib.openSocket).toHaveBeenCalled())
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('a local lock closes the socket and stops typing reaching it', async () => {
    await unlockWith()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    const close = vi.fn()
    const send = vi.fn()
    vi.mocked(terminalLib.openSocket).mockImplementation(
      () => ({ close, send, readyState: 1 }) as unknown as WebSocket)
    vi.mocked(terminalLib.openSocket).mockClear()
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await waitFor(() => expect(terminalLib.openSocket).toHaveBeenCalled())
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
    act(() => lockLib.lock())
    expect(await screen.findByLabelText('terminal password')).toBeTruthy()
    expect(close).toHaveBeenCalled()
    send.mockClear()
    act(() => xterm.onData?.('ls'))
    expect(send).not.toHaveBeenCalled()
  })

  it('a locked refusal on + drops the token and shows the prompt, not raw text', async () => {
    await unlockWith()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await screen.findByText('s1')
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(
      JSON.stringify({ detail: 'the terminal is locked', locked: true }), { status: 403 })))
    fireEvent.click(screen.getByText('+'))
    await waitFor(() => expect(lockLib.hasToken()).toBe(false))
    expect(await screen.findByLabelText('terminal password')).toBeTruthy()
    expect(screen.queryByText('the terminal is locked')).toBeNull()
  })
})

describe('TerminalPanel after a lost connection', () => {
  type Dropping = FakeSocket & { onclose?: (e: { code: number }) => void; onopen?: () => void }
  const last = () => sockets[sockets.length - 1] as Dropping
  const LOST = /Connection lost/
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
  const drop = async () => { last().readyState = 3; await act(async () => { last().onclose?.({ code: 1006 }) }) }

  beforeEach(async () => {
    vi.useFakeTimers()
    vi.mocked(terminalLib.ticketFor).mockReset().mockResolvedValue('t')
    vi.mocked(terminalLib.listSessions).mockReset().mockResolvedValue([handoffRow('h1')])
  })
  afterEach(() => {
    vi.useRealTimers()
    lockLib.lock()
    vi.mocked(terminalLib.ticketFor).mockReset().mockResolvedValue('t')
  })
  const show = async () => {
    const shown = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await wait(0)
    await act(async () => { last().onopen?.() })
    return shown
  }

  it('says so, comes back by itself, and then takes Enter', async () => {
    await show()
    expect(sockets).toHaveLength(1)
    await drop()
    expect(screen.getByText(LOST)).toBeTruthy()
    await wait(1000)
    expect(sockets).toHaveLength(2)
    await act(async () => { last().onopen?.() })
    expect(screen.queryByText(LOST)).toBeNull()
    last().send.mockClear()
    act(() => xterm.onData?.('\r'))
    expect(last().send).toHaveBeenCalledTimes(1)
  })

  it('keeps trying while the server is away', async () => {
    await show()
    vi.mocked(terminalLib.listSessions).mockRejectedValue(new Error('away'))
    await drop()
    await wait(20_000)
    expect(sockets).toHaveLength(1)
    expect(screen.getByText(LOST)).toBeTruthy()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([handoffRow('h1')])
    await wait(5000)
    expect(sockets).toHaveLength(2)
  })

  it('tries at once when the network is back', async () => {
    await show()
    await drop()
    await act(async () => { window.dispatchEvent(new Event('online')) })
    await wait(0)
    expect(sockets).toHaveLength(2)
    await wait(10_000)
    expect(sockets).toHaveLength(2)
  })

  it('asks for the password when the unlock ended meanwhile', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () =>
      new Response(JSON.stringify({ token: 'tok', expires_in: 600 }), { status: 200 })))
    await lockLib.unlock('correct horse')
    render(<TerminalPanel fontSize={14} terminalLock="required" refreshTick={0} />)
    await wait(0)
    vi.mocked(terminalLib.ticketFor).mockRejectedValue(new lockLib.LockedError())
    await drop()
    await wait(1000)
    expect(screen.getByLabelText('terminal password')).toBeTruthy()
    expect(screen.queryByText(LOST)).toBeNull()
    await wait(20_000)
    expect(sockets).toHaveLength(1)
  })

  it('keeps trying for a tab that is chosen meanwhile, too', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' }), row({ id: 's2' })])
    await show()
    vi.mocked(terminalLib.ticketFor).mockRejectedValue(new TypeError('no network'))
    await drop()
    fireEvent.click(screen.getByText('s1'))
    await wait(20_000)
    expect(sockets).toHaveLength(1)
    expect(screen.getByText(LOST)).toBeTruthy()
    vi.mocked(terminalLib.ticketFor).mockClear().mockResolvedValue('t')
    await wait(5000)
    expect(sockets).toHaveLength(2)
    expect(vi.mocked(terminalLib.ticketFor).mock.calls).toEqual([['s1']])
  })

  it('stops with the reason when the server refuses', async () => {
    await show()
    vi.mocked(terminalLib.ticketFor).mockClear().mockRejectedValue(new terminalLib.RefusedError('this device was forgotten'))
    await drop()
    await wait(60_000)
    expect(terminalLib.ticketFor).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(LOST)).toBeNull()
    expect(screen.getByText('this device was forgotten')).toBeTruthy()
  })

  it('does not wait for ever for an answer', async () => {
    await show()
    vi.mocked(terminalLib.listSessions).mockReturnValueOnce(new Promise(() => {}))
    await drop()
    await wait(20_000)
    expect(sockets).toHaveLength(2)
  })

  it('goes on trying when the computer wakes before its network', async () => {
    await show()
    vi.mocked(terminalLib.listSessions).mockRejectedValue(new TypeError('no network'))
    await wait(9_500)
    await drop()
    vi.setSystemTime(Date.now() + 3_600_000)
    await wait(30_000)
    expect(sockets).toHaveLength(1)
    vi.mocked(terminalLib.listSessions).mockResolvedValue([handoffRow('h1')])
    await wait(6000)
    expect(sockets).toHaveLength(2)
  })

  it('does not wait for ever for a tab that is chosen, nor use its late answer', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' }), row({ id: 's2' })])
    await show()
    let late!: (ticket: string) => void
    vi.mocked(terminalLib.ticketFor).mockReturnValueOnce(new Promise(r => { late = r }))
    fireEvent.click(screen.getByText('s1'))
    await wait(15_100)
    expect(screen.getByText(LOST)).toBeTruthy()
    await act(async () => late('late'))
    expect(sockets).toHaveLength(1)
    await wait(2000)
    expect(sockets).toHaveLength(2)
  })

  it('gives up on a connection that never opens', async () => {
    await show()
    await drop()
    await wait(1000)
    expect(sockets).toHaveLength(2)
    last().readyState = 0
    await wait(20_500)
    expect(sockets).toHaveLength(3)
  })

  it('opens nothing once it is closed', async () => {
    const shown = await show()
    let late!: (ticket: string) => void
    vi.mocked(terminalLib.ticketFor).mockReturnValueOnce(new Promise(r => { late = r }))
    await drop()
    await wait(1000)
    shown.unmount()
    late('late')
    await wait(30_000)
    expect(sockets).toHaveLength(1)
  })

  it('comes back after the computer slept, though nobody said that the connection is gone', async () => {
    await show()
    const close = vi.spyOn(last(), 'close')
    await wait(600_000)
    expect(sockets).toHaveLength(1)
    vi.setSystemTime(Date.now() + 3_600_000)
    await wait(10_000)
    expect(close).toHaveBeenCalled()
    expect(sockets).toHaveLength(2)
    await wait(60_000)
    expect(sockets).toHaveLength(2)
  })

  it('stops when the session is gone, as after a restart of the server', async () => {
    await show()
    vi.mocked(terminalLib.listSessions).mockResolvedValue([])
    await drop()
    await wait(20_000)
    expect(sockets).toHaveLength(1)
    expect(screen.queryByText(LOST)).toBeNull()
    expect(xterm.written.join('')).toContain('[this session is over]')
  })

  it('leaves it once another tab is shown, or the window is closed', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' }), row({ id: 's2' })])
    const { unmount } = await show()
    await drop()
    fireEvent.click(screen.getByText('s1'))
    await wait(0)
    expect(vi.mocked(terminalLib.ticketFor).mock.lastCall).toEqual(['s1'])
    await wait(20_000)
    expect(sockets).toHaveLength(2)
    await drop()
    unmount()
    await wait(20_000)
    expect(sockets).toHaveLength(2)
  })
})

describe('TerminalPanel copying', () => {
  const setClipboard = (value: unknown) =>
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
  const show = async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' })])
    const view = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('s1')
    return view.container.querySelector('.terminal-host') as HTMLElement
  }
  afterEach(() => setClipboard(undefined))

  it('lets Option+drag select on a Mac while a program has the mouse', async () => {
    await show()
    expect(xterm.options?.macOptionClickForcesSelection).toBe(true)
  })

  it('offers a Copy button when the browser refuses, and copies on its click', async () => {
    const writeText = vi.fn().mockRejectedValueOnce(new Error('no click')).mockResolvedValue(undefined)
    setClipboard({ writeText })
    const host = await show()
    fireEvent.pointerUp(host)
    act(() => { xterm.osc52?.(`c;${btoa('hello')}`) })
    fireEvent.click(await screen.findByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull())
    expect(writeText).toHaveBeenLastCalledWith('hello')
  })

  it('offers nothing for a copy nobody here just made, such as a replay', async () => {
    setClipboard(undefined)
    await show()
    await act(async () => { xterm.osc52?.(`c;${btoa('old')}`) })
    expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull()
  })
})

describe('a tab asked for from outside', () => {
  const active = (name: string) => screen.getByText(name).closest('button')?.className ?? ''

  it('is the one shown when the window opens for it', async () => {
    vi.mocked(terminalLib.listSessions).mockResolvedValue([row({ id: 's1' }), row({ id: 's2' })])
    const onShown = vi.fn()
    render(<TerminalPanel fontSize={14} refreshTick={0} show="s1" onShown={onShown} />)
    await waitFor(() => expect(onShown).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(active('s1')).toContain('is-active'))
  })

  it('is shown in a window that is open already, also a tab made meanwhile', async () => {
    const list = vi.mocked(terminalLib.listSessions)
    list.mockResolvedValue([row({ id: 's1' })])
    const { rerender } = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('s1')
    list.mockResolvedValue([row({ id: 's1' }), row({ id: 's2' }), row({ id: 's3' })])
    rerender(<TerminalPanel fontSize={14} refreshTick={0} show="s2" onShown={() => {}} />)
    await waitFor(() => expect(active('s2')).toContain('is-active'))
  })

  it('is let go when the listing fails, so that it can be asked for again', async () => {
    const list = vi.mocked(terminalLib.listSessions)
    list.mockResolvedValue([row({ id: 's1' })])
    const onShown = vi.fn()
    const { rerender } = render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await screen.findByText('s1')
    list.mockRejectedValue(new Error('no listing'))
    rerender(<TerminalPanel fontSize={14} refreshTick={0} show="s2" onShown={onShown} />)
    await screen.findByText('no listing')
    expect(onShown).toHaveBeenCalledTimes(1)
  })

  it('is let go when the window cannot list at all', async () => {
    vi.mocked(terminalLib.listSessions).mockRejectedValue(new Error('no listing'))
    const onShown = vi.fn()
    render(<TerminalPanel fontSize={14} refreshTick={0} show="s2" onShown={onShown} />)
    await screen.findByText('no listing')
    expect(onShown).toHaveBeenCalledTimes(1)
  })

  it('is kept when the listing is refused as locked, and shown after the unlock', async () => {
    const token = vi.spyOn(lockLib, 'hasToken').mockReturnValue(true)
    const list = vi.mocked(terminalLib.listSessions)
    list.mockResolvedValue([row({ id: 's1' })])
    const onShown = vi.fn()
    const panel = (show?: string) => (
      <TerminalPanel fontSize={14} refreshTick={0} terminalLock="required" show={show} onShown={onShown} />
    )
    const { rerender } = render(panel())
    await screen.findByText('s1')
    list.mockRejectedValueOnce(new lockLib.LockedError())
    list.mockResolvedValue([row({ id: 's1' }), row({ id: 's2' }), row({ id: 's3' })])
    await act(async () => rerender(panel('s2')))
    expect(onShown).not.toHaveBeenCalled()
    token.mockReturnValue(false)
    rerender(panel('s2'))
    token.mockReturnValue(true)
    await act(async () => rerender(panel('s2')))
    await waitFor(() => expect(active('s2')).toContain('is-active'))
    expect(onShown).toHaveBeenCalledTimes(1)
    token.mockRestore()
  })

  it('is kept when the first listing is refused as locked', async () => {
    vi.mocked(terminalLib.listSessions).mockRejectedValue(new lockLib.LockedError())
    const onShown = vi.fn()
    await act(async () => { render(<TerminalPanel fontSize={14} refreshTick={0} show="s2" onShown={onShown} />) })
    expect(onShown).not.toHaveBeenCalled()
  })
})
