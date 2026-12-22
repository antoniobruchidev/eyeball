import { afterEach, describe, expect, it, vi } from 'vitest'
import { AccessError } from './access'
import { clearLockout, fetchEnv, fetchTasks, phoneLink, rotateToken, setVerdict, startScreenings } from './api'
import { LockedError, UnlockError } from './terminalLock'

/** Capture one fetch call. The module talks to the network and nothing else,
 * so a stubbed global is the whole harness it needs. */
function stubFetch() {
  const calls: { url: string; init: RequestInit }[] = []
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return Promise.resolve({ ok: true, json: () => Promise.resolve({}) } as Response)
  })
  return calls
}

const bodyOf = (call: { init: RequestInit }) => JSON.parse(call.init.body as string)

afterEach(() => vi.unstubAllGlobals())

describe('setVerdict', () => {
  it('sends the version the pane was showing, so the pin is what was seen', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'pass', undefined, 1)
    expect(calls[0].url).toBe('/api/tasks/7/verdict')
    expect(bodyOf(calls[0])).toEqual({
      verdict: 'pass', note: null, preview_version: 1,
    })
  })

  it('sends a null version for a task with no previews', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'fail', 'badge is cut off', null)
    expect(bodyOf(calls[0])).toEqual({
      verdict: 'fail', note: 'badge is cut off', preview_version: null,
    })
  })

  it('identifies itself as the dashboard', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'pass', undefined, 2)
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

describe('startScreenings', () => {
  it('posts ids with the dashboard header', async () => {
    const calls = stubFetch()
    await startScreenings([1, 2])
    expect(calls[0].url).toBe('/api/screenings')
    expect(calls[0].init.method).toBe('POST')
    expect(bodyOf(calls[0])).toEqual({ task_ids: [1, 2] })
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

describe('error responses', () => {
  // Real `Response`s: the env routes go through `gatedJson`, which clones
  // the response to look for a terminal-lock refusal first.
  // Every other route in this client sends `detail` as a plain string —
  // that behaviour must not change.
  it('uses a string detail as the error message', async () => {
    vi.stubGlobal('fetch', () => Promise.resolve(new Response(JSON.stringify({ detail: 'no such service' }), {
      status: 400, statusText: 'Bad Request',
    })))

    await expect(fetchEnv('web')).rejects.toThrow('no such service')
  })

  // The env routes answer a 409 with `detail` as an object — `{ message,
  // entries, revision }` — so stringifying `detail` directly used to hand
  // the human the literal text "[object Object]" at the one moment the
  // message mattered most: their open modal, changed underneath them.
  it('uses detail.message when detail is an object', async () => {
    vi.stubGlobal('fetch', () => Promise.resolve(new Response(JSON.stringify({
        detail: {
          message: '.env changed since you opened it',
          entries: [],
          revision: 'abc123',
        },
      }), {
      status: 409, statusText: 'Conflict',
    })))

    await expect(fetchEnv('web')).rejects.toThrow('.env changed since you opened it')
  })

  // An object `detail` with no `message` key at all — distinct from the
  // case above, where `message` is present. `detail.message` is then
  // `undefined`, and the `?? 'request failed'` fallback must catch that,
  // not surface "undefined" as the error text.
  it('falls back to a generic message when an object detail has no message key', async () => {
    vi.stubGlobal('fetch', () => Promise.resolve(new Response(JSON.stringify({
        detail: { entries: [], revision: 'abc123' },
      }), {
      status: 409, statusText: 'Conflict',
    })))

    await expect(fetchEnv('web')).rejects.toThrow('request failed')
  })
})

describe('terminal-lock gated device routes', () => {
  const reply = (status: number, body: unknown) => ({
    ok: status < 400, status, json: () => Promise.resolve(body),
    clone() { return this },
  } as unknown as Response)

  it('a locked 403 becomes LockedError; a 423 becomes a locked_out UnlockError', async () => {
    vi.stubGlobal('fetch', () => Promise.resolve(reply(403, { locked: true, detail: 'unlock first' })))
    await expect(phoneLink()).rejects.toBeInstanceOf(LockedError)
    vi.stubGlobal('fetch', () => Promise.resolve(reply(423, { locked_out: true, detail: 'out' })))
    await expect(rotateToken('owner')).rejects.toMatchObject({ kind: 'locked_out' })
    await expect(rotateToken('owner')).rejects.toBeInstanceOf(UnlockError)
  })

  it('clearLockout posts to the device and treats 204 as success', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
      calls.push(`${init.method} ${url}`)
      return Promise.resolve(reply(204, null))
    })
    await clearLockout('d 1')
    expect(calls).toEqual(['POST /api/devices/d%201/clear-lockout'])
  })
})

it.each([
  ['device_pending', 'Waiting for the owner to let this device in.'],
  ['device_denied', 'This device is not allowed.'],
])('%s is told in words', async (detail, words) => {
  vi.stubGlobal('fetch', async () => Response.json({ detail }, { status: 403 }))
  const refused = await fetchTasks().catch((e: unknown) => e)
  expect(refused).toBeInstanceOf(AccessError)
  expect((refused as Error).message).toBe(words)
})
