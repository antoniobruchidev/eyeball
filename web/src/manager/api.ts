import { DASHBOARD_HEADERS, gatedJson } from '../lib/api'
import { unlockHeaders, UnlockError } from '../lib/terminalLock'
import type { Added, Folders, Repo, RepoList, SetUp } from './types'

/** Nobody answered: the manager is down, or out of reach. */
export class NoAnswerError extends Error {
  constructor() { super('The repo manager does not answer.') }
}

/** The server does not let this device in (any more). Loading the page again
 * shows what to do about it: the login form, or the wait for the owner. */
export class AccessError extends Error {}

/** Stopping would end this many terminal sessions; null: nobody could count
 * them. Sending the same again with `confirm` goes ahead. */
export class SessionsError extends Error {
  readonly sessions: number | null
  constructor(sessions: number | null) {
    super('open terminal sessions would end')
    this.sessions = sessions
  }
}

const SIGNED_OUT = 'This device is not signed in.'
const REFUSED: Record<string, string> = {
  device_pending: 'Waiting for the owner to let this device in.',
  device_denied: 'This device is not allowed.',
}

/** The answer, with what only the manager says turned into the errors above.
 * The rest is left to the dashboard's `gatedJson`. */
async function send(url: string, init: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await fetch(url, { ...init, headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() } })
  } catch {
    throw new NoAnswerError()
  }
  // A signed-out GET is sent on to the login page.
  if (response.redirected || response.status === 401) throw new AccessError(SIGNED_OUT)
  if (response.ok) return response
  const body = await response.clone().json().catch(() => ({})) as Record<string, unknown>
  if (response.status === 409 && 'sessions' in body) {
    throw new SessionsError(typeof body.sessions === 'number' ? body.sessions : null)
  }
  if (body.no_password === true) throw new UnlockError('no_password', String(body.detail))
  if (typeof body.detail === 'string' && Object.hasOwn(REFUSED, body.detail)) {
    throw new AccessError(REFUSED[body.detail])
  }
  return response
}

function change<T = { ok: true }>(method: string, url: string, body?: unknown): Promise<T> {
  return gatedJson<T>(send(url, { method, body: body === undefined ? undefined : JSON.stringify(body) }))
}

const at = (slug: string) => `/api/repos/${encodeURIComponent(slug)}`

export function fetchRepos(signal?: AbortSignal) {
  return gatedJson<RepoList>(send('/api/repos', { signal }))
}

/** The folders in `path`, or in the home folder. */
export function fetchFolders(path?: string) {
  const query = path === undefined ? '' : `?path=${encodeURIComponent(path)}`
  return gatedJson<Folders>(send(`/api/folders${query}`))
}

export const addRepo = (path: string) => change<Added>('POST', '/api/repos', { path })
export const setUpRepo = (slug: string) => change<SetUp>('POST', `${at(slug)}/setup`)
export const startRepo = (slug: string) => change('POST', `${at(slug)}/start`)
export const stopRepo = (slug: string, confirm: boolean) => change('POST', `${at(slug)}/stop`, { confirm })
export const restartRepo = (slug: string, confirm: boolean) => change('POST', `${at(slug)}/restart`, { confirm })
export const restartManager = () => change('POST', '/api/restart')

/** The answer's `command` is one the user still has to run on the machine. */
export const setBoot = (slug: string, on: boolean) =>
  change<{ command: string | null }>('PUT', `${at(slug)}/boot`, { on })

/** 204, so no body to parse. */
export async function removeRepo(slug: string, confirm: boolean): Promise<void> {
  const response = await send(`${at(slug)}${confirm ? '?confirm=true' : ''}`, { method: 'DELETE' })
  if (!response.ok) await gatedJson<never>(Promise.resolve(response))
}

export type Page = Pick<Location, 'hostname'>

function isLoopback(hostname: string): boolean {
  return hostname === 'localhost' || hostname === '[::1]' || /^127(\.\d+){3}$/.test(hostname)
}

/** Where to open a repo from this page: on the host name the page itself was
 * opened with. null when it cannot be reached from here. */
export function openUrl(repo: Repo, page: Page): string | null {
  const here = isLoopback(page.hostname)
  if (repo.port === null || (!here && !repo.remote)) return null
  // `hostname` keeps the brackets of an IPv6 address.
  return `${!here && repo.secure ? 'https' : 'http'}://${page.hostname}:${repo.port}/`
}
