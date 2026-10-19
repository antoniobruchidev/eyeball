import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as commands from '../lib/commands'
import { CommandsPanel } from './CommandsPanel'

// The reducer and the strings are the real ones; only the network is faked.
vi.mock('../lib/commands', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/commands')>()),
  ticketFor: vi.fn(),
  openCommandsSocket: vi.fn(),
  history: vi.fn(),
  conversation: vi.fn(),
  fullOutput: vi.fn(),
  setKeep: vi.fn(),
  clearHistory: vi.fn(),
  listMuted: vi.fn(),
  mute: vi.fn(),
  unmute: vi.fn(),
  setBudget: vi.fn(),
}))

interface FakeSocket {
  onopen: (() => void) | null
  onmessage: ((e: { data: string }) => void) | null
  onclose: ((e: { code: number }) => void) | null
  onerror: (() => void) | null
  close: ReturnType<typeof vi.fn>
}

let sockets: FakeSocket[] = []

beforeEach(() => {
  sockets = []
  vi.mocked(commands.ticketFor).mockResolvedValue('t')
  vi.mocked(commands.openCommandsSocket).mockImplementation(() => {
    const s: FakeSocket = { onopen: null, onmessage: null, onclose: null, onerror: null, close: vi.fn() }
    sockets.push(s)
    return s as unknown as WebSocket
  })
  vi.mocked(commands.listMuted).mockResolvedValue([])
  vi.mocked(commands.mute).mockImplementation(async program => ({ program, since: '', skipped: 0 }))
  vi.mocked(commands.unmute).mockResolvedValue({ ok: true })
  vi.mocked(commands.history).mockResolvedValue({ conversations: [], usage: null })
  vi.mocked(commands.setBudget).mockResolvedValue({})
})
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.restoreAllMocks() })

const block = (over: Record<string, unknown> = {}) => ({
  id: 'b1', command: 'git status', programs: ['git'], started_at: 1000,
  output: 'On branch main', state: 'ok', exit_code: 0, duration: 2.1, saved: true, ...over,
})

async function mountWith(snapshot: Record<string, unknown>) {
  const onCount = vi.fn()
  const view = render(<CommandsPanel sessionId="s1" onCount={onCount} onOpenHidden={() => {}} />)
  await waitFor(() => expect(sockets.length).toBe(1))
  act(() => {
    sockets[0].onmessage?.({ data: JSON.stringify({ snapshot: { conversation_id: 'c1', blocks: [], usage: null, ...snapshot } }) })
  })
  return { ...view, onCount }
}

describe('CommandsPanel', () => {
  it('renders_a_block_with_label_status_and_ticks', async () => {
    const { onCount } = await mountWith({ blocks: [block({ command: 'cd web && npm test', programs: ['cd', 'npm'] })] })
    expect(screen.getByText('read-only')).toBeTruthy()
    expect(screen.getByText('cd web && npm test')).toBeTruthy()
    expect(screen.getByText('✓ exit 0 · 2.1s')).toBeTruthy()
    expect(screen.getByText("don't show:")).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'cd' })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'npm' })).toBeTruthy()
    expect(onCount).toHaveBeenLastCalledWith(1)
  })

  it('ticking_a_program_mutes_and_updates_every_checkbox', async () => {
    await mountWith({ blocks: [block(), block({ id: 'b2', command: 'git log | grep x', programs: ['git', 'grep'] })] })
    const gits = screen.getAllByRole('checkbox', { name: 'git' }) as HTMLInputElement[]
    expect(gits).toHaveLength(2)
    fireEvent.click(gits[0])
    await waitFor(() => expect(commands.mute).toHaveBeenCalledWith('git'))
    await waitFor(() => expect(gits.every(g => g.checked)).toBe(true))
    // Blocks already shown stay.
    expect(screen.getByText('git status')).toBeTruthy()
    fireEvent.click(gits[1])
    await waitFor(() => expect(commands.unmute).toHaveBeenCalledWith('git'))
    await waitFor(() => expect(gits.every(g => !g.checked)).toBe(true))
  })

  it('back_to_live_appears_when_scrolled_up', async () => {
    await mountWith({ blocks: [block()] })
    expect(screen.queryByText('↓ Back to live')).toBeNull()
    const feed = screen.getByLabelText('Command feed')
    Object.defineProperty(feed, 'scrollHeight', { configurable: true, value: 2000 })
    Object.defineProperty(feed, 'clientHeight', { configurable: true, value: 300 })
    feed.scrollTop = 100
    fireEvent.scroll(feed)
    const jump = screen.getByText('↓ Back to live')
    fireEvent.click(jump)
    expect(feed.scrollTop).toBe(2000)
    expect(screen.queryByText('↓ Back to live')).toBeNull()
  })

  it('history_keep_and_clear_confirm', async () => {
    vi.mocked(commands.history).mockResolvedValue({
      conversations: [{ id: 'c1', startedAt: 1000, lastActive: 1100, commands: 3, bytes: 2 * 1024 * 1024, keep: false }],
      usage: { bytes: 2 * 1024 * 1024, budget: 1024 * 1024 * 1024, warn: false, saving: true, keptBytes: 0 },
    })
    vi.mocked(commands.setKeep).mockResolvedValue({ keep: true })
    vi.mocked(commands.clearHistory).mockResolvedValue({ removed: 1 })
    vi.mocked(commands.conversation).mockResolvedValue([
      { id: 'old', command: 'ls -la', programs: ['ls'], startedAt: 1000, output: 'x', earlierBytes: 0, state: 'ok', exitCode: 0, duration: 0.1, saved: true, notSavedBytes: 0 },
    ])
    await mountWith({})
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByText(/3 commands/)).toBeTruthy()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Keep' }))
    await waitFor(() => expect(commands.setKeep).toHaveBeenCalledWith('c1', true))

    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    fireEvent.click(screen.getByRole('button', { name: 'Clear history' }))
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(commands.clearHistory).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Clear history' }))
    await waitFor(() => expect(commands.clearHistory).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole('button', { name: 'Open' }))
    expect(await screen.findByText('ls -la')).toBeTruthy()
  })

  it('budget_input_saves_config', async () => {
    vi.mocked(commands.history).mockResolvedValue({
      conversations: [], usage: { bytes: 0, budget: 1024 * 1024 * 1024, warn: false, saving: true, keptBytes: 0 },
    })
    await mountWith({})
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    const input = await screen.findByLabelText('Budget (MB)') as HTMLInputElement
    await waitFor(() => expect(input.value).toBe('1024'))
    fireEvent.change(input, { target: { value: '2048' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }))
    await waitFor(() => expect(commands.setBudget).toHaveBeenCalledWith(2048))
  })

  it('unsupported_message', async () => {
    await mountWith({ unsupported: true, blocks: [block({ command: 'echo hook-built' })] })
    expect(screen.getByText("Can't mirror commands from this Claude Code version.")).toBeTruthy()
    // R13: hook-built blocks still show below it.
    expect(screen.getByText('echo hook-built')).toBeTruthy()
  })

  it('linux_and_no_session_messages', async () => {
    await mountWith({ linux: false })
    expect(screen.getByText("Mirroring Claude's commands needs Linux.")).toBeTruthy()
    cleanup()
    render(<CommandsPanel sessionId={null} onCount={() => {}} onOpenHidden={() => {}} />)
    expect(screen.getByText('Open a terminal and run Claude in it to see its commands here.')).toBeTruthy()
  })

  it('usage_warning_and_saving_stopped', async () => {
    await mountWith({
      usage: { bytes: 800 * 1024 * 1024, budget: 1024 * 1024 * 1024, warn: true, saving: false,
        kept_bytes: 1024 * 1024 * 1024 },
      blocks: [block({ saved: false })],
    })
    expect(screen.getByText('Command history is using 800 MB of 1 GB')).toBeTruthy()
    expect(screen.getByText('Command history is full of kept conversations — untick Keep on one to resume saving.')).toBeTruthy()
    expect(screen.getByText('not saved')).toBeTruthy()
  })

  it('full_budget_of_conversations_in_use_says_so', async () => {
    await mountWith({
      usage: { bytes: 1024, budget: 1024, warn: true, saving: false, kept_bytes: 0 },
      blocks: [block({ saved: false, not_saved_bytes: 2 * 1024 * 1024 })],
    })
    expect(screen.getByText('Command history is full — the conversations still in use fill the budget. Raise the budget or wait for them to end.')).toBeTruthy()
    expect(screen.queryByText(/untick Keep/)).toBeNull()
    expect(screen.getByText('not saved: 2 MB more')).toBeTruthy()
  })

  it('a_new_conversation_clears_the_feed', async () => {
    const { onCount } = await mountWith({ blocks: [block()] })
    expect(screen.getByText('git status')).toBeTruthy()
    act(() => {
      sockets[0].onmessage?.({ data: JSON.stringify({ conversation: 'c2' }) })
      sockets[0].onmessage?.({ data: JSON.stringify({ start: { id: 'n1', command: 'pwd -P', programs: ['pwd'], started_at: 1 } }) })
    })
    expect(screen.queryByText('git status')).toBeNull()
    expect(screen.getByText('pwd -P')).toBeTruthy()
    expect(onCount).toHaveBeenLastCalledWith(1)
  })

  it('a_truncated_block_offers_its_full_output', async () => {
    vi.mocked(commands.fullOutput).mockResolvedValue('early\nlate')
    await mountWith({ blocks: [block({ output: 'late', earlier_bytes: 6 })] })
    expect(screen.getByText('6 earlier bytes in the log')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show full output' }))
    await waitFor(() => expect(commands.fullOutput).toHaveBeenCalledWith('c1', 'b1'))
    expect(await screen.findByText(/early/)).toBeTruthy()
    expect(screen.queryByText('6 earlier bytes in the log')).toBeNull()
  })

  it('a_running_truncated_block_waits_for_its_end_to_offer_the_log', async () => {
    await mountWith({ blocks: [block({ state: 'running', output: 'late', earlier_bytes: 6 })] })
    expect(screen.getByText('6 earlier bytes in the log')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Show full output' })).toBeNull()
  })

  it('a_failed_full_output_fetch_says_why', async () => {
    vi.mocked(commands.fullOutput).mockRejectedValue(new Error('no command'))
    await mountWith({ blocks: [block({ output: 'late', earlier_bytes: 6 })] })
    fireEvent.click(screen.getByRole('button', { name: 'Show full output' }))
    expect(await screen.findByText('no command')).toBeTruthy()
  })

  it('output_is_text_not_html', async () => {
    const { container } = await mountWith({ blocks: [block({ output: '<b>x</b>' })] })
    const pre = container.querySelector('pre')!
    expect(pre.textContent).toBe('<b>x</b>')
    expect(pre.querySelector('b')).toBeNull()
  })

  it('offers_reattach_on_1013', async () => {
    await mountWith({ blocks: [block()] })
    act(() => { sockets[0].onclose?.({ code: 1013 }) })
    fireEvent.click(screen.getByRole('button', { name: 'Reattach' }))
    await waitFor(() => expect(sockets.length).toBe(2))
  })

  it('running_block_output_follows_its_tail_while_the_feed_follows', async () => {
    const { container } = await mountWith({ blocks: [block({ state: 'running', exit_code: null, duration: null })] })
    const pre = container.querySelector('pre')!
    Object.defineProperty(pre, 'scrollHeight', { configurable: true, value: 900 })
    act(() => { sockets[0].onmessage?.({ data: JSON.stringify({ output: { id: 'b1', text: '\nmore' } }) }) })
    expect(pre.scrollTop).toBe(900)

    // Scrolled up in the feed: the block's own output stays where it is.
    const feed = screen.getByLabelText('Command feed')
    Object.defineProperty(feed, 'scrollHeight', { configurable: true, value: 2000 })
    Object.defineProperty(feed, 'clientHeight', { configurable: true, value: 300 })
    feed.scrollTop = 100
    fireEvent.scroll(feed)
    pre.scrollTop = 10
    Object.defineProperty(pre, 'scrollHeight', { configurable: true, value: 1200 })
    act(() => { sockets[0].onmessage?.({ data: JSON.stringify({ output: { id: 'b1', text: '\nagain' } }) }) })
    expect(pre.scrollTop).toBe(10)
  })

  it('running_status_ticks_each_second_and_stops_when_the_block_ends', async () => {
    // Faked only after mounting: waitFor polls on real timers.
    await mountWith({})
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    try {
      vi.setSystemTime(1000 * 1000)
      act(() => {
        sockets[0].onmessage?.({ data: JSON.stringify({ start: { id: 'b1', command: 'sleep 3', programs: ['sleep'], started_at: 1000 } }) })
      })
      expect(screen.getByText('running 0s')).toBeTruthy()
      act(() => { vi.advanceTimersByTime(3000) })
      expect(screen.getByText('running 3s')).toBeTruthy()
      expect(vi.getTimerCount()).toBe(1)
      act(() => {
        sockets[0].onmessage?.({ data: JSON.stringify({ end: { id: 'b1', state: 'ok', exit_code: 0, duration: 3.2 } }) })
      })
      expect(screen.getByText('✓ exit 0 · 3.2s')).toBeTruthy()
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('ticket_failure_offers_reattach', async () => {
    vi.mocked(commands.ticketFor).mockRejectedValueOnce(new Error('no such session'))
    render(<CommandsPanel sessionId="s1" onCount={() => {}} onOpenHidden={() => {}} />)
    expect(await screen.findByText('no such session')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reattach' }))
    await waitFor(() => expect(sockets.length).toBe(1))
    // A fresh attach clears the old error.
    expect(screen.queryByText('no such session')).toBeNull()
  })

  it('budget_save_is_disabled_when_empty', async () => {
    vi.mocked(commands.history).mockResolvedValue({
      conversations: [], usage: { bytes: 0, budget: 1024 * 1024 * 1024, warn: false, saving: true, keptBytes: 0 },
    })
    await mountWith({})
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    const input = await screen.findByLabelText('Budget (MB)') as HTMLInputElement
    await waitFor(() => expect(input.value).toBe('1024'))
    fireEvent.change(input, { target: { value: '' } })
    expect((screen.getByRole('button', { name: 'Save budget' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('closes_the_old_socket_when_the_session_changes', async () => {
    const view = await mountWith({ blocks: [block()] })
    view.rerender(<CommandsPanel sessionId="s2" onCount={() => {}} onOpenHidden={() => {}} />)
    expect(sockets[0].close).toHaveBeenCalled()
    await waitFor(() => expect(sockets.length).toBe(2))
    expect(commands.ticketFor).toHaveBeenLastCalledWith('s2')
    // A late frame from the old socket is ignored.
    act(() => {
      sockets[0].onmessage?.({ data: JSON.stringify({ snapshot: { blocks: [block({ command: 'stale' })] } }) })
    })
    expect(screen.queryByText('stale')).toBeNull()
  })
})
