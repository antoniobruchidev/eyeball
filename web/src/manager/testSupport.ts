import { vi } from 'vitest'
import type { Adoption, Machine, MoveResult, OldService, Repo } from './types'

/** What the tests of the manager page share: rows, and a server to answer. */

export function aRepo(over: Partial<Repo> = {}): Repo {
  return {
    slug: 'my-app', server_id: 'abc', name: 'my-app', path: '/home/me/code/my-app',
    state: 'running', port: 7317, preview_port: 7318, secure: false, remote: false, host: null,
    to_check: 3, failed: 1, at_boot: true, outdated: false, restart_needed: false,
    custom_address: false, log: [], hooks: 'ok', ...over,
  }
}

export function aMachine(over: Partial<Machine> = {}): Machine {
  return {
    id: 'm1', name: 'my-box', boot_supported: true, terminal_lock: 'none',
    network_error: null, restart_needed: false, instance: 'first', remote: false,
    network_host: '127.0.0.1', tailscale: '100.64.0.7', ...over,
  }
}

export function aService(slug = 'my-app', over: Partial<OldService> = {}): OldService {
  return {
    unit: `eyeball@${slug}.service`, fragment: '/home/me/.config/systemd/user/eyeball@.service',
    repo: {
      slug, path: `/home/me/code/${slug}`, at_boot: true, tester: false, probe: false,
      network: null, terminal: true, voice: false,
    },
    ports: [7327, 7328], env_names: [], drops: [], notes: [], blocked: null,
    was_enabled: true, was_active: true, sessions: 0, ...over,
  }
}

export function aResult(name = 'my-app', over: Partial<MoveResult> = {}): MoveResult {
  return { name, moved: true, message: null, at: 1, ...over }
}

export function anAdoption(over: Partial<Adoption> = {}): Adoption {
  return {
    units: [], units_error: null, common_network: null,
    manager_service: { ready: true, message: null, command: null },
    busy: false, running: null, waiting: [], batch: {}, results: {}, problem: null, ...over,
  }
}

export function answer(status: number, body?: unknown): Response {
  return body === undefined ? new Response(null, { status }) : Response.json(body, { status })
}

export interface Call { method: string; url: string; body: unknown; headers: Record<string, string> }
type Handler = (call: Call) => Response | Promise<Response>

const REPEATED = ['GET /api/repos', 'GET /api/devices', 'GET /api/adoption']

/** Answers `fetch` by "METHOD /path" (the query is left out of the key but
 * not of the call) and records every call but those the page repeats. */
export function serve(routes: Record<string, Handler>) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const call: Call = {
      method: init.method ?? 'GET', url,
      body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined,
      headers: init.headers as Record<string, string>,
    }
    const key = `${call.method} ${url.split('?')[0]}`
    if (!REPEATED.includes(key)) calls.push(call)
    const handler = routes[key]
    if (!handler) throw new Error(`the test has no answer for ${key}`)
    return handler(call)
  }))
  return calls
}

/** A promise the test settles when it wants to. */
export function later<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}

/** Let what is on screen count as having been there for a while, without the
 * wait. Undone by `vi.restoreAllMocks`. */
export function letSettle() {
  const now = performance.now()
  vi.spyOn(performance, 'now').mockReturnValue(now + 1000)
}
