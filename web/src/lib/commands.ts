/** Client for the read-only commands window: the live socket's reducer, the
 * history/mute fetch helpers, and the strings the window shows.
 *
 * The wire is snake_case (the server's idiom); everything past `applyFrame`
 * and the fetch helpers is camelCase. */
import type { CommandBlock, Conversation, MutedProgram, Usage } from '../types'

const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

async function json<T>(responsePromise: Promise<Response>): Promise<T> {
  const response = await responsePromise
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.json() as Promise<T>
}

export interface FeedState {
  conversationId: string | null
  blocks: CommandBlock[]
  unsupported: boolean
  usage: Usage | null
  /** True until a snapshot says the server cannot watch processes. */
  linux: boolean
}

export const emptyFeed: FeedState = {
  conversationId: null, blocks: [], unsupported: false, usage: null, linux: true,
}

type Wire = Record<string, unknown>

const isObject = (v: unknown): v is Wire => typeof v === 'object' && v !== null && !Array.isArray(v)

const STATES = ['running', 'ok', 'failed', 'finished'] as const

/** A block keeps only this much of its live output, the same tail the
 * server keeps for a viewer attaching mid-command (R17); the whole log is
 * on disk and in History once the command ends. Bounds a `yes` in memory. */
export const LIVE_OUTPUT_CHARS = 1_000_000

const count = (v: unknown) => (typeof v === 'number' && v > 0 ? v : 0)

const utf8 = new TextEncoder()

function toBlock(raw: unknown): CommandBlock | null {
  if (!isObject(raw) || typeof raw.id !== 'string') return null
  const state = STATES.find((s) => s === raw.state) ?? 'finished'
  return {
    id: raw.id,
    command: typeof raw.command === 'string' ? raw.command : '',
    programs: Array.isArray(raw.programs) ? raw.programs.filter((p) => typeof p === 'string') : [],
    startedAt: typeof raw.started_at === 'number' ? raw.started_at : 0,
    output: typeof raw.output === 'string' ? raw.output : '',
    earlierBytes: count(raw.earlier_bytes),
    state,
    exitCode: typeof raw.exit_code === 'number' ? raw.exit_code : null,
    duration: typeof raw.duration === 'number' ? raw.duration : null,
    saved: raw.saved !== false,
    notSavedBytes: count(raw.not_saved_bytes),
  }
}

function toUsage(raw: unknown): Usage | null {
  if (!isObject(raw) || typeof raw.bytes !== 'number' || typeof raw.budget !== 'number') return null
  return {
    bytes: raw.bytes, budget: raw.budget, warn: raw.warn === true, saving: raw.saving !== false,
    keptBytes: count(raw.kept_bytes),
  }
}

/** Fold one socket frame into the feed. Pure; an unreadable or unknown frame
 * returns `state` itself so a caller can skip the re-render. */
export function applyFrame(state: FeedState, frame: unknown): FeedState {
  if (!isObject(frame)) return state

  if (isObject(frame.snapshot)) {
    const s = frame.snapshot
    const blocks = Array.isArray(s.blocks)
      ? s.blocks.map(toBlock).filter((b): b is CommandBlock => b !== null)
      : []
    return {
      conversationId: typeof s.conversation_id === 'string' ? s.conversation_id : null,
      blocks,
      unsupported: s.unsupported === true,
      usage: toUsage(s.usage),
      linux: s.linux !== false,
    }
  }

  // Claude started a new conversation in this terminal: the old one's
  // blocks are History now, and the shape gets a fresh look.
  if (typeof frame.conversation === 'string') {
    if (frame.conversation === state.conversationId) return state
    return { ...state, conversationId: frame.conversation, blocks: [], unsupported: false }
  }

  if (isObject(frame.start)) {
    const block = toBlock({ ...frame.start, state: 'running' })
    if (!block || state.blocks.some((b) => b.id === block.id)) return state
    return { ...state, blocks: [...state.blocks, block] }
  }

  if (isObject(frame.output)) {
    const { id, text } = frame.output
    if (typeof text !== 'string' || !state.blocks.some((b) => b.id === id)) return state
    return {
      ...state,
      blocks: state.blocks.map((b) => {
        if (b.id !== id) return b
        const whole = b.output + text
        if (whole.length <= LIVE_OUTPUT_CHARS) return { ...b, output: whole }
        // Counted in bytes, as the server counts the log's.
        const dropped = utf8.encode(whole.slice(0, whole.length - LIVE_OUTPUT_CHARS)).length
        return { ...b, output: whole.slice(-LIVE_OUTPUT_CHARS), earlierBytes: b.earlierBytes + dropped }
      }),
    }
  }

  if (isObject(frame.end)) {
    const e = frame.end
    if (!state.blocks.some((b) => b.id === e.id)) return state
    const outcome = STATES.find((s) => s === e.state) ?? 'finished'
    // A second `end` for the same id is a late outcome correcting `finished`.
    return {
      ...state,
      blocks: state.blocks.map((b) => (b.id === e.id ? {
        ...b,
        state: outcome,
        exitCode: typeof e.exit_code === 'number' ? e.exit_code : null,
        duration: typeof e.duration === 'number' ? e.duration : null,
        saved: e.saved !== false,
        notSavedBytes: count(e.not_saved_bytes),
      } : b)),
    }
  }

  if (frame.unsupported === true) return { ...state, unsupported: true }

  if ('usage' in frame) {
    const usage = toUsage(frame.usage)
    return usage ? { ...state, usage } : state
  }

  return state
}

/** The commands socket takes the same single-use ticket as the terminal's
 * (`ticketFor` in lib/terminal.ts); its frames are JSON text. */
export function openCommandsSocket(ticket: string, origin: string = window.location.origin): WebSocket {
  const url = new URL(origin)
  const scheme = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return new WebSocket(`${scheme}//${url.host}/api/commands/ws?ticket=${encodeURIComponent(ticket)}`)
}

export { ticketFor } from './terminal'

interface WireConversation {
  id: string
  started_at: number
  last_active: number
  commands: number
  bytes: number
  keep: boolean
}

export async function history(): Promise<{ conversations: Conversation[]; usage: Usage | null }> {
  const body = await json<{ conversations: WireConversation[]; usage: unknown }>(
    fetch('/api/commands/history', { headers: DASHBOARD_HEADERS }),
  )
  return {
    conversations: body.conversations.map((c) => ({
      id: c.id, startedAt: c.started_at, lastActive: c.last_active,
      commands: c.commands, bytes: c.bytes, keep: c.keep,
    })),
    usage: toUsage(body.usage),
  }
}

/** A stored conversation's commands. Stored records name the id `task_id`
 * and carry `not_saved_bytes` instead of `saved`. */
export async function conversation(id: string): Promise<CommandBlock[]> {
  const body = await json<{ commands: Wire[] }>(
    fetch(`/api/commands/history/${encodeURIComponent(id)}`, { headers: DASHBOARD_HEADERS }),
  )
  return body.commands
    .map((r) => toBlock({ ...r, id: r.task_id, saved: !r.not_saved_bytes }))
    .filter((b): b is CommandBlock => b !== null)
}

/** One command's whole log, as text (the server sends its bytes; the
 * browser decodes them). Can be tens of megabytes: only on request. */
export async function fullOutput(conversationId: string, id: string): Promise<string> {
  const response = await fetch(
    `/api/commands/history/${encodeURIComponent(conversationId)}/${encodeURIComponent(id)}/output`,
    { headers: DASHBOARD_HEADERS },
  )
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.text()
}

export function setKeep(id: string, keep: boolean): Promise<{ keep: boolean }> {
  return json(fetch(`/api/commands/history/${encodeURIComponent(id)}/keep`, {
    method: 'PUT', headers: DASHBOARD_HEADERS, body: JSON.stringify({ keep }),
  }))
}

export function clearHistory(): Promise<{ removed: number }> {
  return json(fetch('/api/commands/clear', { method: 'POST', headers: DASHBOARD_HEADERS }))
}

export async function listMuted(): Promise<MutedProgram[]> {
  const body = await json<{ muted: MutedProgram[] }>(
    fetch('/api/commands/muted', { headers: DASHBOARD_HEADERS }),
  )
  return body.muted
}

// The route takes `{program:path}`, so a `/` in `./run.sh` or `/usr/bin/git`
// is legal; encodeURIComponent still escapes it, which the server decodes.
export function mute(program: string): Promise<MutedProgram> {
  return json(fetch(`/api/commands/muted/${encodeURIComponent(program)}`, {
    method: 'PUT', headers: DASHBOARD_HEADERS,
  }))
}

export function unmute(program: string): Promise<{ ok: boolean }> {
  return json(fetch(`/api/commands/muted/${encodeURIComponent(program)}`, {
    method: 'DELETE', headers: DASHBOARD_HEADERS,
  }))
}

export function setBudget(mb: number): Promise<unknown> {
  return json(fetch('/api/config', {
    method: 'PUT', headers: DASHBOARD_HEADERS, body: JSON.stringify({ commands_budget_mb: mb }),
  }))
}

/** `now` and `startedAt` are both epoch seconds. */
export function statusLabel(b: CommandBlock, now: number): string {
  if (b.state === 'running') return `running ${Math.max(0, Math.floor(now - b.startedAt))}s`
  const took = b.duration === null ? '' : ` · ${b.duration.toFixed(1)}s`
  if (b.state === 'ok') return `✓ exit ${b.exitCode ?? 0}${took}`
  if (b.state === 'failed') {
    return `${b.exitCode === null ? '✗ failed' : `✗ exit ${b.exitCode}`}${took}`
  }
  return `finished${took}`
}

const KiB = 1024
const MiB = 1024 * KiB
const GiB = 1024 * MiB

export function formatSize(bytes: number): string {
  if (bytes < KiB) return `${bytes} bytes`
  const [n, unit] = bytes >= GiB ? [bytes / GiB, 'GB']
    : bytes >= MiB ? [bytes / MiB, 'MB'] : [bytes / KiB, 'KB']
  return `${Number(n.toFixed(1))} ${unit}`
}

export function notSavedLabel(b: CommandBlock): string {
  return b.notSavedBytes > 0 ? `not saved: ${formatSize(b.notSavedBytes)} more` : 'not saved'
}

export function earlierLabel(bytes: number): string {
  return `${bytes.toLocaleString('en-US')} earlier bytes in the log`
}

export const FULL_OF_KEPT =
  'Command history is full of kept conversations — untick Keep on one to resume saving.'
export const FULL_OF_IN_USE =
  'Command history is full — the conversations still in use fill the budget. Raise the budget or wait for them to end.'

/** Why saving stopped: unticking Keep only helps when kept bytes fill it;
 * otherwise the conversations still running do. */
export function fullBudgetMessage(u: Usage): string {
  return u.keptBytes >= u.budget ? FULL_OF_KEPT : FULL_OF_IN_USE
}

export function formatUsage(u: Usage): string {
  return `Command history is using ${formatSize(u.bytes)} of ${formatSize(u.budget)}`
}
