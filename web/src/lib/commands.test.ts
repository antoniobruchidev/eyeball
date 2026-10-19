import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  LIVE_OUTPUT_CHARS, applyFrame, emptyFeed, formatUsage, openCommandsSocket, setBudget, statusLabel,
  type FeedState,
} from './commands'
import type { CommandBlock } from '../types'

const block = (over: Partial<CommandBlock> = {}): CommandBlock => ({
  id: 'a', command: 'ls', programs: ['ls'], startedAt: 100, output: '', state: 'running',
  exitCode: null, duration: null, saved: true, ...over,
})
const feed = (blocks: CommandBlock[] = []): FeedState => ({ ...emptyFeed, blocks })

describe('applyFrame', () => {
  it('replaces the feed from a snapshot, mapping snake_case', () => {
    const next = applyFrame(feed([block()]), { snapshot: {
      conversation_id: 'c1', unsupported: false, linux: false,
      usage: { bytes: 5, budget: 10, warn: true, saving: false },
      blocks: [{ id: 'z', command: 'git status', programs: ['git'], started_at: 7, output: 'x',
        state: 'ok', exit_code: 0, duration: 1.5, saved: false }],
    } })
    expect(next).toEqual({
      conversationId: 'c1', unsupported: false, linux: false,
      usage: { bytes: 5, budget: 10, warn: true, saving: false },
      blocks: [{ id: 'z', command: 'git status', programs: ['git'], startedAt: 7, output: 'x',
        state: 'ok', exitCode: 0, duration: 1.5, saved: false }],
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
  })

  it('ignores output and end for unknown ids', () => {
    const s = feed([block()])
    expect(applyFrame(s, { output: { id: 'nope', text: 'y' } })).toBe(s)
    expect(applyFrame(s, { end: { id: 'nope', state: 'ok', exit_code: 0, duration: 1, saved: true } })).toBe(s)
  })

  it('applies end, and a second end overwrites the first', () => {
    const s = applyFrame(feed([block()]), { end: { id: 'a', state: 'finished', exit_code: null, duration: 3, saved: true } })
    expect(s.blocks[0]).toMatchObject({ state: 'finished', exitCode: null, duration: 3 })
    const fixed = applyFrame(s, { end: { id: 'a', state: 'failed', exit_code: 2, duration: 3.2, saved: false } })
    expect(fixed.blocks[0]).toMatchObject({ state: 'failed', exitCode: 2, duration: 3.2, saved: false })
  })

  it('handles unsupported and usage', () => {
    expect(applyFrame(feed(), { unsupported: true }).unsupported).toBe(true)
    const next = applyFrame(feed(), { usage: { bytes: 1, budget: 2, warn: false, saving: true } })
    expect(next.usage).toEqual({ bytes: 1, budget: 2, warn: false, saving: true })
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
})

describe('formatUsage', () => {
  it('uses MB below 1 GiB and GB from 1 GiB', () => {
    const MB = 1024 * 1024
    expect(formatUsage({ bytes: 790 * MB, budget: 1024 * MB, warn: false, saving: true }))
      .toBe('Command history is using 790 MB of 1 GB')
    expect(formatUsage({ bytes: 1536 * MB, budget: 2048 * MB, warn: true, saving: true }))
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
})
