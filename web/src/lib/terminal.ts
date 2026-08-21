import type { TerminalSession } from '../types'

const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.json() as Promise<T>
}

export async function openSession(): Promise<TerminalSession> {
  return json(await fetch('/api/terminal/sessions', { method: 'POST', headers: DASHBOARD_HEADERS }))
}

export async function listSessions(): Promise<TerminalSession[]> {
  const body = await json<{ sessions: TerminalSession[] }>(
    await fetch('/api/terminal/sessions', { headers: DASHBOARD_HEADERS }),
  )
  return body.sessions
}

export async function closeSession(id: string): Promise<void> {
  await json(await fetch(`/api/terminal/sessions/${id}`, {
    method: 'DELETE', headers: DASHBOARD_HEADERS,
  }))
}

/** A ticket is single-use and lives about ten seconds.
 *
 * Fetch one immediately before opening the socket, never ahead of time —
 * it is the only thing standing between a page you happen to have open and
 * this shell, and the shortness is the point. */
export async function ticketFor(id: string): Promise<string> {
  const body = await json<{ ticket: string }>(
    await fetch(`/api/terminal/sessions/${id}/ticket`, {
      method: 'POST', headers: DASHBOARD_HEADERS,
    }),
  )
  return body.ticket
}

export function wsUrl(ticket: string, origin: string = window.location.origin): string {
  const url = new URL(origin)
  const scheme = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${url.host}/api/terminal/ws?ticket=${encodeURIComponent(ticket)}`
}

export type Down =
  | { kind: 'bytes'; data: ArrayBuffer }
  | { kind: 'exit'; status: number | null }
  | { kind: 'ignored' }

export function decodeDown(event: MessageEvent): Down {
  if (typeof event.data !== 'string') return { kind: 'bytes', data: event.data as ArrayBuffer }
  try {
    const parsed = JSON.parse(event.data)
    if (parsed?.exit) return { kind: 'exit', status: parsed.exit.status ?? null }
  } catch {
    // A control frame we cannot read is not worth tearing the session
    // down for; the bytes channel is what carries the session's meaning.
  }
  return { kind: 'ignored' }
}

export function encodeResize(cols: number, rows: number): string {
  return JSON.stringify({ resize: { cols, rows } })
}

export function debounce<T extends unknown[]>(fn: (...args: T) => void, wait: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  return (...args: T) => {
    if (timer !== undefined) clearTimeout(timer)
    timer = setTimeout(() => fn(...args), wait)
  }
}

/** How far to translate the terminal so one row shows the cursor's row.
 *
 * The collapsed drawer is a clip over a full-size terminal, never a
 * one-row pty: telling a running Claude session it is one row tall would
 * destroy the layout being peeked at. */
export function peekOffset(cursorY: number, rowHeight: number): number {
  // Guarded rather than `-Math.max(cursorY, 0) * rowHeight`: multiplying
  // zero by a negative sign yields -0 in JS, and the test's toBe(0) (an
  // Object.is check) rejects that — a real CSS transform of "-0px" is
  // harmless, but the sign is not worth carrying past this function.
  const rows = Math.max(cursorY, 0)
  return rows === 0 ? 0 : -rows * rowHeight
}
