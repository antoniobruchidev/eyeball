import type { TerminalSession } from '../types'
import { hasToken, isLockedResponse, lock, LockedError, UNLOCK_HEADER, unlockHeaders } from './terminalLock'

const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

/** The server answered no: asking again would change nothing. */
export class RefusedError extends Error {}

async function json<T>(responsePromise: Promise<Response>): Promise<T> {
  const held = unlockHeaders()[UNLOCK_HEADER]  // as the request was just sent with
  const response = await responsePromise
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    // The server says this client is locked: whatever token we hold is dead.
    if (isLockedResponse(body)) {
      // A late answer about an old token says nothing about the one typed for since.
      if (held !== unlockHeaders()[UNLOCK_HEADER] && hasToken()) throw new Error(body.detail)
      lock()
      throw new LockedError(body.detail)
    }
    const detail = body.detail ?? 'request failed'
    throw response.status < 500 ? new RefusedError(detail) : new Error(detail)
  }
  return response.json() as Promise<T>
}

export function openSession(): Promise<TerminalSession> {
  return json(fetch('/api/terminal/sessions', {
    method: 'POST', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
  }))
}

export async function listSessions(): Promise<TerminalSession[]> {
  const body = await json<{ sessions: TerminalSession[] }>(
    fetch('/api/terminal/sessions', { headers: DASHBOARD_HEADERS }),
  )
  return body.sessions
}

export function closeSession(id: string): Promise<void> {
  return json(fetch(`/api/terminal/sessions/${id}`, {
    method: 'DELETE', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
  }))
}

/** A ticket is single-use and lives about ten seconds.
 *
 * Fetch one immediately before opening the socket, never ahead of time —
 * it is the only thing standing between a page you happen to have open and
 * this shell, and the shortness is the point. */
export async function ticketFor(id: string): Promise<string> {
  const body = await json<{ ticket: string }>(
    fetch(`/api/terminal/sessions/${id}/ticket`, {
      method: 'POST', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
    }),
  )
  return body.ticket
}

export function wsUrl(
  ticket: string, origin: string = window.location.origin, path = '/api/terminal/ws',
): string {
  const url = new URL(origin)
  const scheme = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${url.host}${path}?ticket=${encodeURIComponent(ticket)}`
}

/** The one place that opens the terminal socket.
 *
 * A WebSocket's default `binaryType` is `'blob'`, and this session's binary
 * frames are raw PTY bytes that `decodeDown` needs as an `ArrayBuffer` to
 * tell apart from a misconfigured socket. Setting it here, before returning
 * the socket to a caller, means no call site can forget it and no PTY frame
 * can silently arrive as a `Blob` instead. */
export function openSocket(ticket: string, origin?: string): WebSocket {
  const socket = new WebSocket(wsUrl(ticket, origin))
  socket.binaryType = 'arraybuffer'
  return socket
}

export type Down =
  | { kind: 'bytes'; data: ArrayBuffer }
  | { kind: 'exit'; status: number | null }
  | { kind: 'ignored' }

export function decodeDown(event: MessageEvent): Down {
  if (event.data instanceof ArrayBuffer) return { kind: 'bytes', data: event.data }
  if (typeof event.data !== 'string') {
    // Not a string and not an ArrayBuffer — a Blob, most likely, which means
    // whatever opened this socket did not go through `openSocket` and set
    // `binaryType = 'arraybuffer'`. That is a wiring bug, not a frame this
    // session sent; there is nothing meaningful to decode it into.
    return { kind: 'ignored' }
  }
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

/** Send only if the socket can actually take it.
 *
 * `send()` on a CONNECTING socket throws `InvalidStateError`, and the
 * socket is assigned to the drawer's ref before `onopen` ever fires — so
 * every keystroke and every debounced resize in that window used to throw.
 * On the phone-over-a-tunnel path this feature exists for, the window is
 * hundreds of milliseconds, which is several characters of typing.
 *
 * Dropping is the right answer rather than queueing: a keystroke lost
 * during the handshake is one the human retypes, whereas a queue would
 * replay it into a shell that has meanwhile shown a prompt it was never
 * meant for. Returns whether it went, which is what makes it testable. */
export function sendIfOpen(
  socket: WebSocket | null | undefined,
  data: Parameters<WebSocket['send']>[0],
): boolean {
  if (!socket || socket.readyState !== WebSocket.OPEN) return false
  socket.send(data)
  return true
}

/** Debounced wrapper with an explicit `cancel`.
 *
 * A component that unmounts inside the debounce window must be able to drop
 * the pending call rather than have it fire later against a socket that is
 * already closed — `cancel` is what Task 10's cleanup calls. */
export function debounce<T extends unknown[]>(fn: (...args: T) => void, wait: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  const debounced = (...args: T) => {
    if (timer !== undefined) clearTimeout(timer)
    timer = setTimeout(() => fn(...args), wait)
  }
  debounced.cancel = () => {
    if (timer !== undefined) clearTimeout(timer)
    timer = undefined
  }
  return debounced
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

/** A new shell that prints its greeting or prompt could garble what is typed into it: once it has said something, it has
 * to be silent this long. */
const QUIET_MS = 300
const QUIET_WITHIN_MS = 3000
const OPENS_WITHIN_MS = 10_000

/** A new tab in whose shell `command` is run. It is typed, since the route that opens a tab takes no command. If that
 * failed, the tab is there without it. */
export async function openSessionWith(command: string): Promise<{ id: string; typed: boolean }> {
  const { id } = await openSession()
  const typed = await ticketFor(id).then(ticket => typeOnceQuiet(openSocket(ticket), `${command}\r`), () => false)
  return { id, typed }
}

function typeOnceQuiet(socket: WebSocket, text: string): Promise<boolean> {
  return new Promise(resolve => {
    let typed = false
    let quiet: ReturnType<typeof setTimeout> | undefined
    const end = () => {
      clearTimeout(quiet)
      clearTimeout(limit)
      socket.onmessage = null
      socket.close()
      resolve(typed)
    }
    const type = () => {
      clearTimeout(limit)
      typed = sendIfOpen(socket, new TextEncoder().encode(text))
      limit = setTimeout(end, QUIET_MS)  // not at once, so that it is on its way
    }
    let limit = setTimeout(end, OPENS_WITHIN_MS)
    socket.onopen = () => {
      clearTimeout(limit)
      limit = setTimeout(end, QUIET_WITHIN_MS)
    }
    socket.onmessage = () => {
      if (typed) return
      clearTimeout(quiet)
      quiet = setTimeout(type, QUIET_MS)
    }
    socket.onclose = end
  })
}
