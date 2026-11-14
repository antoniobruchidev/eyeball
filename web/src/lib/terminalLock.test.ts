import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  hasToken, installHiddenLock, isLockedResponse, lock, subscribe, unlock, unlockHeaders, UnlockError,
} from './terminalLock'

const reply = (status: number, body: unknown) =>
  vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }))

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => {
  lock()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('unlock', () => {
  it('holds the token in memory only and sends it as a header', async () => {
    const fetchMock = reply(200, { token: 'tok123', expires_in: 600 })
    vi.stubGlobal('fetch', fetchMock)
    await unlock('hunter22!')
    expect(hasToken()).toBe(true)
    expect(unlockHeaders()).toEqual({ 'x-eyeball-terminal-unlock': 'tok123' })
    expect(JSON.stringify({ ...localStorage })).not.toContain('tok123')
    expect(JSON.stringify({ ...sessionStorage })).not.toContain('tok123')
    expect(document.cookie).not.toContain('tok123')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/terminal/unlock')
  })

  it('a null token (loopback) holds nothing', async () => {
    vi.stubGlobal('fetch', reply(200, { token: null, expires_in: null }))
    await unlock('x')
    expect(hasToken()).toBe(false)
    expect(unlockHeaders()).toEqual({})
  })

  it.each([
    [403, { detail: 'wrong password', remaining: 3 }, 'wrong', 3],
    [423, { detail: 'out', locked_out: true }, 'locked_out', undefined],
    [429, { detail: 'later' }, 'blocked', undefined],
    [403, { detail: 'set one', no_password: true }, 'no_password', undefined],
  ])('maps %s to a kind', async (status, body, kind, remaining) => {
    vi.stubGlobal('fetch', reply(status as number, body))
    const err = await unlock('x').catch(e => e)
    expect(err).toBeInstanceOf(UnlockError)
    expect(err.kind).toBe(kind)
    expect(err.remaining).toBe(remaining)
    expect(hasToken()).toBe(false)
  })
})

describe('lock', () => {
  it('drops the token, tells the server which token, and notifies', async () => {
    const fetchMock = reply(200, { token: 'abc', expires_in: 600 })
    vi.stubGlobal('fetch', fetchMock)
    await unlock('x')
    const seen = vi.fn()
    const off = subscribe(seen)
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    lock()
    off()
    expect(hasToken()).toBe(false)
    expect(seen).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[1]
    expect(url).toBe('/api/terminal/lock')
    expect(init.headers['x-eyeball-terminal-unlock']).toBe('abc')
  })
})

describe('isLockedResponse', () => {
  it('is true only for the locked body', () => {
    expect(isLockedResponse({ detail: 'the terminal is locked', locked: true })).toBe(true)
    expect(isLockedResponse({ detail: 'nope' })).toBe(false)
    expect(isLockedResponse(null)).toBe(false)
  })
})

describe('installHiddenLock', () => {
  const setHidden = (hidden: boolean) => {
    Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  }
  let off: () => void
  beforeEach(async () => {
    vi.stubGlobal('fetch', reply(200, { token: 'abc', expires_in: 600 }))
    await unlock('x')
    off = installHiddenLock()
  })
  afterEach(() => { off(); setHidden(false) })

  it('drops the token after 30 s hidden', () => {
    setHidden(true)
    vi.advanceTimersByTime(29_999)
    expect(hasToken()).toBe(true)
    vi.advanceTimersByTime(1)
    expect(hasToken()).toBe(false)
  })

  it('keeps it when the page is visible again at 29 s', () => {
    setHidden(true)
    vi.advanceTimersByTime(29_000)
    setHidden(false)
    vi.advanceTimersByTime(60_000)
    expect(hasToken()).toBe(true)
  })
})
