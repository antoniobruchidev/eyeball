import { afterEach, describe, expect, it, vi } from 'vitest'
import { UnlockError } from '../lib/terminalLock'
import { AccessError, fetchDevices, fetchRepos, openUrl, removeRepo, SessionsError, startRepo, stopRepo, TooLongError } from './api'
import { answer, aRepo, serve } from './testSupport'

afterEach(() => { vi.unstubAllGlobals() })

describe('openUrl', () => {
  const at = (url: string) => new URL(url)
  it.each([
    // On this machine it is always plain http, whatever other devices get.
    ['http://127.0.0.1:7307/', { secure: true, remote: true }, 'http://127.0.0.1:7317/'],
    ['http://localhost:7307/', { remote: false }, 'http://localhost:7317/'],
    ['http://[::1]:7307/', { remote: false }, 'http://[::1]:7317/'],
    ['https://my-box.example.ts.net:7307/', { secure: true, remote: true }, 'https://my-box.example.ts.net:7317/'],
    ['http://192.0.2.7:7307/', { secure: false, remote: true }, 'http://192.0.2.7:7317/'],
    // The scheme is the repo's, not the page's.
    ['https://my-box.example:7307/', { secure: false, remote: true }, 'http://my-box.example:7317/'],
    ['http://[2001:db8::7]:7307/', { secure: false, remote: true }, 'http://[2001:db8::7]:7317/'],
    // Not a loopback address, only a name that starts like one.
    ['http://127.example.com:7307/', { secure: true, remote: true }, 'https://127.example.com:7317/'],
  ])('from %s with %o', (page, repo, expected) => {
    expect(openUrl(aRepo(repo), at(page))).toBe(expected)
  })

  it('is null where the repo cannot be reached', () => {
    expect(openUrl(aRepo({ remote: false }), at('http://192.0.2.7:7307/'))).toBeNull()
    expect(openUrl(aRepo({ port: null }), at('http://127.0.0.1:7307/'))).toBeNull()
  })
})

describe('answers', () => {
  it('a 409 with a count is a question, also when nobody knows the count', async () => {
    serve({ 'POST /api/repos/my-app/stop': () => answer(409, { detail: 'x', sessions: null }) })
    const error = await stopRepo('my-app', false).catch(e => e)
    expect(error).toBeInstanceOf(SessionsError)
    expect(error.sessions).toBeNull()
  })

  it('any other 409 is an error with the message of the server', async () => {
    serve({ 'POST /api/repos/my-app/start': () => answer(409, { detail: 'my-app is busy' }) })
    await expect(startRepo('my-app')).rejects.toThrow('my-app is busy')
  })

  it('no password on the host is told apart from a locked page', async () => {
    serve({ 'POST /api/repos/my-app/start': () => answer(403, { detail: 'x', no_password: true }) })
    const error = await startRepo('my-app').catch(e => e)
    expect(error).toBeInstanceOf(UnlockError)
    expect(error.kind).toBe('no_password')
  })

  it('removing has no body to read, and says when it is confirmed', async () => {
    const calls = serve({ 'DELETE /api/repos/my-app': () => answer(204) })
    await removeRepo('my-app', false)
    await removeRepo('my-app', true)
    expect(calls.map(c => c.url)).toEqual(['/api/repos/my-app', '/api/repos/my-app?confirm=true'])
  })

  it.each([
    ['device_pending', 'Waiting for the owner to let this device in.'],
    ['device_denied', 'This device is not allowed.'],
  ])('%s is said in words', async (detail, message) => {
    serve({ 'GET /api/repos': () => answer(403, { detail }) })
    const error = await fetchRepos().catch(e => e)
    expect(error).toBeInstanceOf(AccessError)
    expect(error.message).toBe(message)
  })

  it('being sent to the login page, or a 401, means signed out', async () => {
    const page = new Response('<!doctype html>')
    Object.defineProperty(page, 'redirected', { value: true })
    serve({
      'GET /api/repos': () => page,
      'POST /api/repos/my-app/start': () => new Response('remote access requires login', { status: 401 }),
    })
    await expect(fetchRepos()).rejects.toThrow('This device is not signed in.')
    await expect(startRepo('my-app')).rejects.toThrow('This device is not signed in.')
  })
})

describe('a change nobody answers', () => {
  afterEach(() => { vi.useRealTimers() })

  it.each([
    ['stop', () => stopRepo('my-app', true)],
    ['remove', () => removeRepo('my-app', true)],
  ])('%s is given time to finish, then says that it may still go on', async (_, change) => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal!.addEventListener('abort', () => reject(new DOMException('gone', 'AbortError')))
    })))
    const failed = vi.fn()
    const done = change().catch(failed)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(failed).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(60_000)
    await done
    expect(failed.mock.calls[0][0]).toBeInstanceOf(TooLongError)
    expect(failed.mock.calls[0][0].message).toContain('may still be going on')
  })
})

describe('fetchDevices', () => {
  it('tells a manager for this machine only from one without devices', async () => {
    const none = { devices: [], returns: [], tokens: { owner: true, tester: false, probe: false } }
    serve({ 'GET /api/devices': () => answer(200, none) })
    expect(await fetchDevices()).toEqual(none)
    serve({ 'GET /api/devices': () => answer(404, { detail: 'no remote access' }) })
    expect(await fetchDevices()).toBe('this_machine_only')
  })
})
