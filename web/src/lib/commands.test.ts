import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  FULL_OF_KEPT, FULL_OF_IN_USE, LIVE_OUTPUT_CHARS, applyFrame, conversation, earlierLabel, emptyFeed,
  formatSize, formatUsage, fullBudgetMessage, fullOutput, notSavedLabel, openCommandsSocket,
  setBudget, statusLabel, type FeedState,
} from './commands'
import type { CommandBlock } from '../types'

const block = (over: Partial<CommandBlock> = {}): CommandBlock => ({
  id: 'a', command: 'ls', programs: ['ls'], startedAt: 100, output: '', state: 'running',
  exitCode: null, duration: null, saved: true, notSavedBytes: 0, earlierBytes: 0, ...over,
})
const feed = (blocks: CommandBlock[] = []): FeedState => ({ ...emptyFeed, blocks })

describe('applyFrame', () => {
  it('replaces the feed from a snapshot, mapping snake_case', () => {
    const next = applyFrame(feed([block()]), { snapshot: {
      conversation_id: 'c1', unsupported: false, linux: false,
      usage: { bytes: 5, budget: 10, warn: true, saving: false, kept_bytes: 3 },
      blocks: [{ id: 'z', command: 'git status', programs: ['git'], started_at: 7, output: 'x',
        state: 'ok', exit_code: 0, duration: 1.5, saved: false, not_saved_bytes: 9,
        earlier_bytes: 40 }],
    } })
    expect(next).toEqual({
      conversationId: 'c1', unsupported: false, linux: false,
      usage: { bytes: 5, budget: 10, warn: true, saving: false, keptBytes: 3 },
      blocks: [{ id: 'z', command: 'git status', programs: ['git'], startedAt: 7, output: 'x',
        state: 'ok', exitCode: 0, duration: 1.5, saved: false, notSavedBytes: 9,
        earlierBytes: 40 }],
    })
  })

  it('defaults linux to true', () => {
    expect(emptyFeed.linux).toBe(true)
  })

  it('appends a started block and ignores a duplicate id', () => {
    const wire = { start: { id: 'a', command: 'ls', programs: ['ls'], started_at: 100 } }
    const once = applyFrame(feed(), wire)
    expect(once.blocks).toEqual([block()])
    expect(applyFrame(once, { start: { ...wire.start, command: 'other' } })).toBe(once)
  })

  it('appends output to the block with that id only', () => {
    const s = feed([block({ id: 'a', output: 'x' }), block({ id: 'b' })])
    const next = applyFrame(s, { output: { id: 'a', text: 'y' } })
    expect(next.blocks.map((b) => b.output)).toEqual(['xy', ''])
  })

  it('keeps only the last LIVE_OUTPUT_CHARS of a block\'s live output (R17)', () => {
    expect(LIVE_OUTPUT_CHARS).toBe(1_000_000)
    const start = feed([block({ output: 'a'.repeat(LIVE_OUTPUT_CHARS - 2) })])
    const next = applyFrame(start, { output: { id: 'a', text: 'bcde' } })
    expect(next.blocks[0].output).toHaveLength(LIVE_OUTPUT_CHARS)
    expect(next.blocks[0].output.endsWith('aabcde')).toBe(true)
    // What was dropped is counted, in bytes, so the block can offer the log.
    expect(next.blocks[0].earlierBytes).toBe(2)
    const wide = applyFrame(next, { output: { id: 'a', text: 'éé' } })
    expect(wide.blocks[0].earlierBytes).toBe(4)
  })

  it('a new conversation starts the feed over', () => {
    const s = { ...feed([block()]), conversationId: 'c1', unsupported: true }
    const next = applyFrame(s, { conversation: 'c2' })
    expect(next).toMatchObject({ conversationId: 'c2', blocks: [], unsupported: false })
    expect(applyFrame(next, { conversation: 'c2' })).toBe(next)
    expect(applyFrame(next, { conversation: 7 })).toBe(next)
  })

  it('ignores output and end for unknown ids', () => {
    const s = feed([block()])
    expect(applyFrame(s, { output: { id: 'nope', text: 'y' } })).toBe(s)
    expect(applyFrame(s, { end: { id: 'nope', state: 'ok', exit_code: 0, duration: 1, saved: true } })).toBe(s)
  })

  it('applies end, and a second end overwrites the first', () => {
    const s = applyFrame(feed([block()]), { end: { id: 'a', state: 'finished', exit_code: null, duration: 3, saved: true } })
    expect(s.blocks[0]).toMatchObject({ state: 'finished', exitCode: null, duration: 3 })
    const fixed = applyFrame(s, { end: { id: 'a', state: 'failed', exit_code: 2, duration: 3.2, saved: false, not_saved_bytes: 12 } })
    expect(fixed.blocks[0]).toMatchObject({ state: 'failed', exitCode: 2, duration: 3.2, saved: false, notSavedBytes: 12 })
  })

  it('handles unsupported and usage', () => {
    expect(applyFrame(feed(), { unsupported: true }).unsupported).toBe(true)
    const next = applyFrame(feed(), { usage: { bytes: 1, budget: 2, warn: false, saving: true } })
    expect(next.usage).toEqual({ bytes: 1, budget: 2, warn: false, saving: true, keptBytes: 0 })
  })

  it('returns the same state for unknown or malformed frames', () => {
    const s = feed([block()])
    expect(applyFrame(s, { mystery: 1 })).toBe(s)
    expect(applyFrame(s, null)).toBe(s)
    expect(applyFrame(s, 'text')).toBe(s)
  })
})

describe('statusLabel', () => {
  it('formats each state', () => {
    expect(statusLabel(block({ startedAt: 100 }), 104.9)).toBe('running 4s')
    expect(statusLabel(block({ state: 'ok', exitCode: 0, duration: 2.1 }), 0)).toBe('✓ exit 0 · 2.1s')
    expect(statusLabel(block({ state: 'failed', exitCode: 1, duration: 6.2 }), 0)).toBe('✗ exit 1 · 6.2s')
    expect(statusLabel(block({ state: 'failed', exitCode: null, duration: 6.2 }), 0)).toBe('✗ failed · 6.2s')
    expect(statusLabel(block({ state: 'finished', duration: 3 }), 0)).toBe('finished · 3.0s')
  })

  it('shows no duration for a hook-built block', () => {
    expect(statusLabel(block({ state: 'ok', exitCode: 0, duration: null }), 0)).toBe('✓ exit 0')
  })
})

describe('labels', () => {
  it('says how much was not saved', () => {
    expect(notSavedLabel(block({ saved: false, notSavedBytes: 0 }))).toBe('not saved')
    expect(notSavedLabel(block({ saved: false, notSavedBytes: 3 * 1024 * 1024 }))).toBe('not saved: 3 MB more')
  })

  it('counts the bytes before the tail', () => {
    expect(earlierLabel(1234567)).toBe('1,234,567 earlier bytes in the log')
  })

  it('formats small sizes in KB and bytes', () => {
    expect(formatSize(512)).toBe('512 bytes')
    expect(formatSize(1536)).toBe('1.5 KB')
    expect(formatSize(5 * 1024 * 1024)).toBe('5 MB')
  })

  it('names what fills the budget', () => {
    const usage = { bytes: 100, budget: 100, warn: true, saving: false }
    expect(fullBudgetMessage({ ...usage, keptBytes: 100 })).toBe(FULL_OF_KEPT)
    expect(fullBudgetMessage({ ...usage, keptBytes: 40 })).toBe(FULL_OF_IN_USE)
    expect(FULL_OF_IN_USE).toBe('Command history is full — the conversations still in use fill the budget. Raise the budget or wait for them to end.')
  })
})

describe('formatUsage', () => {
  it('uses MB below 1 GiB and GB from 1 GiB', () => {
    const MB = 1024 * 1024
    expect(formatUsage({ bytes: 790 * MB, budget: 1024 * MB, warn: false, saving: true, keptBytes: 0 }))
      .toBe('Command history is using 790 MB of 1 GB')
    expect(formatUsage({ bytes: 1536 * MB, budget: 2048 * MB, warn: true, saving: true, keptBytes: 0 }))
      .toBe('Command history is using 1.5 GB of 2 GB')
  })
})

describe('network helpers', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens the commands path with the ticket', () => {
    const urls: string[] = []
    vi.stubGlobal('WebSocket', class { constructor(u: string) { urls.push(u) } })
    openCommandsSocket('t 1', 'https://example.com')
    expect(urls).toEqual(['wss://example.com/api/commands/ws?ticket=t%201'])
  })

  it('setBudget PUTs commands_budget_mb', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    await setBudget(512)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/config')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({ commands_budget_mb: 512 })
  })

  it('fullOutput GETs one command\'s log as text', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, text: async () => 'all of it' })
    vi.stubGlobal('fetch', fetchMock)
    expect(await fullOutput('c 1', 'hook-ab')).toBe('all of it')
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/commands/history/c%201/hook-ab/output')
    expect(init.headers['x-eyeball-dashboard']).toBe('1')
  })

  it('conversation maps stored records, unsaved and earlier counts too', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ commands: [
      { task_id: 't', command: 'ls', programs: ['ls'], started_at: 1, output: 'x', state: 'ok',
        exit_code: 0, duration: null, not_saved_bytes: 5, earlier_bytes: 7 },
    ] }) }))
    const [b] = await conversation('c1')
    expect(b).toMatchObject({ id: 't', saved: false, notSavedBytes: 5, earlierBytes: 7, duration: null })
  })
})
