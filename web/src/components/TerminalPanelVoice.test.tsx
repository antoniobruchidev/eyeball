import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TerminalPanel } from './TerminalPanel'
import * as terminalLib from '../lib/terminal'
import * as lockLib from '../lib/terminalLock'

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    options: Record<string, unknown> = {}
    cols = 80
    rows = 24
    loadAddon() {}
    parser = { registerOscHandler() { return { dispose() {} } } }
    open() {}
    write() {}
    reset() {}
    focus() {}
    dispose() {}
    onData() { return { dispose() {} } }
    onResize() { return { dispose() {} } }
    attachCustomKeyEventHandler() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))
vi.mock('../lib/terminal', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/terminal')>()),
  listSessions: vi.fn(),
  ticketFor: vi.fn().mockResolvedValue('t'),
  openSocket: vi.fn(),
}))

class FakeRecorder {
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  start() {}
  stop() {
    this.ondataavailable?.({ data: new Blob(['clip'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

// The real VoiceButton inside the real panel: a locked refusal drops the
// token, which used to unmount the button and lose the recording.
describe('TerminalPanel voice with the real VoiceButton', () => {
  let fetchMock: ReturnType<typeof vi.fn>
  beforeEach(async () => {
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
    Object.defineProperty(navigator, 'mediaDevices', {
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop() {} }] }) },
      configurable: true,
    })
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })
    vi.stubGlobal('MediaRecorder', FakeRecorder)
    fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ token: 'tok', expires_in: 600 }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await lockLib.unlock('pw')
    vi.mocked(terminalLib.listSessions).mockResolvedValue([{
      id: 's1', created_at: '2026-10-21T10:00:01Z', exited: false, exit_status: null, clients: 0,
      kept: false, handoff: null,
    }])
    vi.mocked(terminalLib.openSocket).mockImplementation(
      () => ({ close() {}, send() {}, readyState: 1 }) as unknown as WebSocket)
  })
  afterEach(() => {
    lockLib.lock()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('keeps the clip through a locked refusal and resends it after unlock', async () => {
    render(<TerminalPanel fontSize={14} voice terminalLock="required" refreshTick={0} />)
    const mic = await screen.findByRole('button', { name: 'record a voice message' })
    await act(async () => { fireEvent.click(mic) })
    fetchMock.mockResolvedValueOnce(new Response(
      JSON.stringify({ detail: 'the terminal is locked', locked: true }), { status: 403 }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    // Exactly one prompt, and the waiting clip's message.
    expect(await screen.findByText(/Unlock to send what you recorded/)).toBeTruthy()
    expect(screen.getAllByLabelText('terminal password').length).toBe(1)
    expect(lockLib.hasToken()).toBe(false)

    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ token: 'tk2', expires_in: 600 }), { status: 200 }))
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ text: 'run the tests', injected: true }), { status: 200 }))
    fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(screen.getByText('sent: run the tests')).toBeTruthy())
    const resend = fetchMock.mock.calls.find(c => String(c[0]).endsWith('/voice?proof=1') && c[1].headers['x-eyeball-terminal-unlock'] === 'tk2')
    expect(resend).toBeTruthy()
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('shows a disabled mic with the reason and link when voice is off', async () => {
    render(<TerminalPanel fontSize={14} voiceStatus="unreachable" voiceHelp="https://example.test/t#readme"
      refreshTick={0} />)
    const mic = await screen.findByRole('button', { name: 'voice unavailable' }) as HTMLButtonElement
    expect(mic.disabled).toBe(true)
    expect(screen.getByText(/transcribe is not running/)).toBeTruthy()
    expect(screen.getByRole('link').getAttribute('href')).toBe('https://example.test/t#readme')
  })

  it('shows no voice control when the server reports no voice status', async () => {
    render(<TerminalPanel fontSize={14} refreshTick={0} />)
    await waitFor(() => expect(terminalLib.listSessions).toHaveBeenCalled())
    await act(async () => {})
    expect(screen.queryByRole('button', { name: 'voice unavailable' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'record a voice message' })).toBeNull()
  })
})
