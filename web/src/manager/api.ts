import { DASHBOARD_HEADERS, gatedJson } from '../lib/api'
import { unlockHeaders, UnlockError } from '../lib/terminalLock'
import type { PairAllInfo } from '../lib/phoneLink'
import type { DeviceList } from '../types'
import type {
  Added, Adoption, AdoptRequest, Folders, MachineChanges, MachineSettings, Repo, RepoChanges, RepoList,
  RepoSettings, SetUp,
} from './types'

/** Longer than any change should take: stopping a repo can take 50 seconds. */
const CHANGE_MS = 120_000

/** Nobody answered: the manager is down, or out of reach. */
export class NoAnswerError extends Error {
  constructor() { super('The repo manager does not answer.') }
}

/** A change that was sent and not answered in time. */
export class TooLongError extends Error {
  constructor() {
    super('The repo manager has not answered for two minutes. The change may still be going on: '
      + 'look at the list before you try again.')
  }
}

/** The server does not let this device in (any more). Loading the page again
 * shows what to do about it: the login form, or the wait for the owner. */
export class AccessError extends Error {}

/** Other devices do not reach this manager, so it has none to list. */
export class NoDevicesError extends Error {}

/** Stopping would end this many terminal sessions; null: nobody could count
 * them. Sending the same again with `confirm` goes ahead. */
export class SessionsError extends Error {
  readonly sessions: number | null
  /** The same for each service, where several were to be stopped. */
  readonly units: Record<string, number | null>
  constructor(sessions: number | null, units: Record<string, number | null> = {}) {
    super('open terminal sessions would end')
    this.sessions = sessions
    this.units = units
  }
}

const SIGNED_OUT = 'This device is not signed in.'
const REFUSED: Record<string, string> = {
  device_pending: 'Waiting for the owner to let this device in.',
  device_denied: 'This device is not allowed.',
}

function sent(url: string, init: RequestInit): Promise<Response> {
  return fetch(url, { ...init, headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() } })
}

/** `sent` for a change, which is not waited for without end. */
async function sentChange(url: string, init: RequestInit): Promise<Response> {
  const own = new AbortController()
  const timer = setTimeout(() => own.abort(), CHANGE_MS)
  try {
    return await sent(url, { ...init, signal: own.signal })
  } catch (e) {
    throw own.signal.aborted ? new TooLongError() : e
  } finally {
    clearTimeout(timer)
  }
}

/** The answer, with what only the manager says turned into the errors above.
 * The rest is left to the dashboard's `gatedJson`. */
async function send(url: string, init: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await (init.method ? sentChange : sent)(url, init)
  } catch (e) {
    throw e instanceof TooLongError ? e : new NoAnswerError()
  }
  // A signed-out GET is sent on to the login page.
  if (response.redirected || response.status === 401) throw new AccessError(SIGNED_OUT)
  if (response.ok) return response
  const body = await response.clone().json().catch(() => ({})) as Record<string, unknown>
  if (response.status === 409 && 'sessions' in body) {
    throw new SessionsError(
      typeof body.sessions === 'number' ? body.sessions : null,
      body.units as Record<string, number | null> | undefined,
    )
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

/** The owner's devices; only for a manager that other devices reach. */
export async function fetchDevices(signal?: AbortSignal) {
  const response = await send('/api/devices', { signal })
  if (response.status === 404) throw new NoDevicesError('This manager has no list of devices.')
  return gatedJson<DeviceList>(Promise.resolve(response))
}

/** What pairs a phone with every repo. Holds tokens: not to be kept. */
export const fetchPhoneLinks = () => gatedJson<PairAllInfo>(send('/api/phone-link/all'))

/** This manager's address with the owner token in it: not to be kept. */
export const fetchLoginLink = () => gatedJson<{ url: string }>(send('/api/login-link'))

export function fetchAdoption(signal?: AbortSignal) {
  return gatedJson<Adoption>(send('/api/adoption', { signal }))
}

export const adopt = (request: AdoptRequest) => change('POST', '/api/adoption', request)

export const fetchSettings = () => gatedJson<MachineSettings>(send('/api/settings'))
export const fetchRepoSettings = (slug: string) => gatedJson<RepoSettings>(send(`${at(slug)}/settings`))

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
export const saveSettings = (changes: MachineChanges) =>
  change<MachineSettings>('PUT', '/api/settings', changes)
export const saveRepoSettings = (slug: string, changes: RepoChanges) =>
  change<RepoSettings>('PUT', `${at(slug)}/settings`, changes)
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

/** Whether an address, or the host of a page's, means this computer only. */
export function isLoopback(hostname: string): boolean {
  return hostname === 'localhost' || /^(::1|\[::1\])$/.test(hostname) || /^127(\.\d+){3}$/.test(hostname)
}

/** Where to open a repo from this page: on the host name the page itself was
 * opened with. null when it cannot be reached from here. */
export function openUrl(repo: Repo, page: Page): string | null {
  const here = isLoopback(page.hostname)
  if (repo.port === null || (!here && !repo.remote)) return null
  // `hostname` keeps the brackets of an IPv6 address.
  return `${!here && repo.secure ? 'https' : 'http'}://${page.hostname}:${repo.port}/`
}
