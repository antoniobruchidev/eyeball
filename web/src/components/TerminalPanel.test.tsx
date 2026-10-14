import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TerminalPanel } from './TerminalPanel'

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
    write() {}
    focus() {}
    dispose() {}
    onData() { return { dispose() {} } }
    onResize() { return { dispose() {} } }
    attachCustomKeyEventHandler() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))
vi.mock('./VoiceButton', () => ({ VoiceButton: () => <button>mic</button> }))
vi.mock('../lib/terminal', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/terminal')>()),
  listSessions: vi.fn().mockResolvedValue([{ id: 's1', title: 'one', exited: false }]),
  ticketFor: vi.fn().mockResolvedValue('t'),
  openSocket: vi.fn(() => ({ close() {}, addEventListener() {}, send() {}, readyState: 0 })),
}))

vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} })

describe('TerminalPanel voice button', () => {
  it('renders no mic button without voice', async () => {
    render(<TerminalPanel fontSize={14} />)
    await screen.findByText(/s1/)
    expect(screen.queryByText('mic')).toBeNull()
  })

  it('renders the mic button with voice', async () => {
    render(<TerminalPanel fontSize={14} voice />)
    expect(await screen.findByText('mic')).toBeTruthy()
  })
})
