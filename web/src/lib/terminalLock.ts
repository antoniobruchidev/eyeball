/** The terminal lock, browser side: a remote dashboard types the terminal
 * password once and holds the server's unlock token in this module's
 * memory, nowhere else. A reload, a closed tab and, unless the longer unlock
 * is on, `installHiddenLock`'s grace period all drop it; the password itself is never kept. */

export const UNLOCK_HEADER = 'x-eyeball-terminal-unlock'
export const HIDDEN_GRACE_MS = 30_000
/** The server closes a socket with this when its unlock ended (idle, locked,
 * revoked); it is neither the 1013 slow-viewer drop nor a finished shell. */
export const LOCKED_CLOSE_CODE = 4002

const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

export type UnlockErrorKind = 'wrong' | 'locked_out' | 'blocked' | 'no_password'

export class UnlockError extends Error {
  readonly kind: UnlockErrorKind
  readonly remaining?: number
  constructor(kind: UnlockErrorKind, message: string, remaining?: number) {
    super(message)
    this.kind = kind
    this.remaining = remaining
  }
}

/** A gated route refused because this client holds no (or an ended) unlock. */
export class LockedError extends Error {
  constructor(message = 'the terminal is locked') {
    super(message)
  }
}

let token: string | null = null
/** Whether a hidden page locks itself: as the server said with the unlock. An older one says nothing. */
let locksHidden = true

const saysLocksHidden = (body: { hidden_seconds?: unknown }) => body.hidden_seconds !== null
const listeners = new Set<() => void>()

function notify() {
  listeners.forEach(fn => fn())
}

export function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

export function hasToken(): boolean {
  return token !== null
}

export function unlockHeaders(): Record<string, string> {
  return token === null ? {} : { [UNLOCK_HEADER]: token }
}

export function isLockedResponse(body: unknown): boolean {
  return typeof body === 'object' && body !== null && (body as { locked?: unknown }).locked === true
}

export async function unlock(password: string): Promise<void> {
  const response = await fetch('/api/terminal/unlock', {
    method: 'POST',
    headers: DASHBOARD_HEADERS,
    body: JSON.stringify({ password }),
  })
  const body = await response.json().catch(() => ({} as Record<string, unknown>))
  if (response.ok) {
    // Loopback answers `token: null`: nothing is gated there, nothing to hold.
    token = typeof body.token === 'string' ? body.token : null
    locksHidden = saysLocksHidden(body)
    notify()
    return
  }
  const detail = typeof body.detail === 'string' ? body.detail : 'could not unlock'
  if (response.status === 423 || body.locked_out === true) throw new UnlockError('locked_out', detail)
  if (response.status === 429) throw new UnlockError('blocked', detail)
  if (body.no_password === true) throw new UnlockError('no_password', detail)
  if (response.status === 403) {
    throw new UnlockError('wrong', detail, typeof body.remaining === 'number' ? body.remaining : undefined)
  }
  throw new Error(detail)
}

/** Drop the token now; tell the server so the token dies there too. The
 * call is best effort, a page that is being hidden may not finish it. */
export function lock(): void {
  const held = token
  if (held === null) return
  token = null
  notify()
  void fetch('/api/terminal/lock', {
    method: 'POST',
    headers: { ...DASHBOARD_HEADERS, [UNLOCK_HEADER]: held },
    keepalive: true,
  }).catch(() => {})
}

/** `lock`, for a page that has been hidden a while: not where the longer unlock is on. */
export function lockHidden(): void {
  if (locksHidden) lock()
}

/** The longer unlock, for the whole computer. Null where there is no lock, or the server is older. */
export async function fetchLongUnlock(): Promise<boolean | null> {
  const response = await fetch('/api/terminal/lock-times', { headers: DASHBOARD_HEADERS })
  if (!response.ok) return null
  const body = await response.json() as { long?: unknown }
  return typeof body.long === 'boolean' ? body.long : null
}

/** Needs the unlock. This page follows at once, others with their next unlock. */
export async function saveLongUnlock(long: boolean): Promise<void> {
  const response = await fetch('/api/terminal/lock-times', {
    method: 'PUT', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() }, body: JSON.stringify({ long }),
  })
  const body = await response.json().catch(() => ({} as Record<string, unknown>))
  if (response.ok) {
    locksHidden = saysLocksHidden(body)
    return
  }
  const detail = typeof body.detail === 'string' ? body.detail : 'could not save'
  if (isLockedResponse(body)) {
    lock()
    throw new LockedError(detail)
  }
  if (body.locked_out === true) throw new UnlockError('locked_out', detail)
  if (body.no_password === true) throw new UnlockError('no_password', detail)
  throw new Error(detail)
}

/** Lock once the page has been hidden for `graceMs`; coming back first
 * cancels it. Returns the uninstall function. */
export function installHiddenLock(doc: Document = document, graceMs = HIDDEN_GRACE_MS): () => void {
  return onceHidden(lockHidden, doc, graceMs)
}

/** `act` whenever the page has been hidden for `graceMs`; returns the
 * uninstall function. */
export function onceHidden(act: () => void, doc: Document = document, graceMs = HIDDEN_GRACE_MS): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined
  const clear = () => {
    if (timer !== undefined) clearTimeout(timer)
    timer = undefined
  }
  const onChange = () => {
    clear()
    if (doc.hidden) timer = setTimeout(() => { timer = undefined; act() }, graceMs)
  }
  doc.addEventListener('visibilitychange', onChange)
  return () => {
    clear()
    doc.removeEventListener('visibilitychange', onChange)
  }
}
