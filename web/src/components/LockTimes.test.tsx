import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { hasToken, installHiddenLock, lock, unlock } from '../lib/terminalLock'
import { LockNow, LockTimes } from './LockTimes'

const answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const LONG = { expires_in: 28800, hidden_seconds: null, background_seconds: 1800 }
const SHORT = { expires_in: 600, hidden_seconds: 30, background_seconds: 0 }

/** A server with the setting, and a lock that `unlock` opens. */
function server(start: boolean) {
  const at = { long: start, open: false, puts: [] as unknown[] }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    if (url === '/api/terminal/unlock') { at.open = true; return answer(200, { token: 'tok', ...(at.long ? LONG : SHORT) }) }
    if (url === '/api/terminal/lock') { at.open = false; return new Response(null, { status: 204 }) }
    if (init.method !== 'PUT') return answer(200, { long: at.long })
    at.puts.push(JSON.parse(init.body as string))
    const held = (init.headers as Record<string, string>)['x-eyeball-terminal-unlock']
    if (!at.open || held !== 'tok') return answer(403, { detail: 'the terminal is locked', locked: true })
    at.long = (at.puts[at.puts.length - 1] as { long: boolean }).long
    return answer(200, { long: at.long, ...(at.long ? LONG : SHORT) })
  }))
  return at
}
const box = () => screen.findByRole<HTMLInputElement>('checkbox', { name: 'Stay unlocked longer' })
const hide = (hidden: boolean) => {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
  document.dispatchEvent(new Event('visibilitychange'))
}
const hiddenAWhile = async () => {
  vi.useFakeTimers()
  hide(true)
  await act(() => vi.advanceTimersByTimeAsync(3_600_000))
}

afterEach(() => { vi.useRealTimers(); lock(); hide(false); vi.unstubAllGlobals() })

describe('LockTimes', () => {
  it('asks for the password before it turns the longer unlock on', async () => {
    const at = server(false)
    render(<LockTimes />)
    fireEvent.click(await box())
    const field = await screen.findByLabelText('terminal password')
    expect(at.long).toBe(false)
    expect((await box()).checked).toBe(false)
    fireEvent.change(field, { target: { value: 'correct horse' } })
    fireEvent.submit(field.closest('form')!)
    await waitFor(async () => expect((await box()).checked).toBe(true))
    expect(at.long).toBe(true)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect(screen.getByText(/8 hours without activity/)).toBeTruthy()
  })

  it('a hidden page follows the setting at once', async () => {
    server(false)
    const off = installHiddenLock()
    await unlock('correct horse')
    render(<LockTimes />)
    fireEvent.click(await box())
    await waitFor(async () => expect((await box()).checked).toBe(true))
    await hiddenAWhile()
    expect(hasToken()).toBe(true)
    vi.useRealTimers()
    hide(false)
    fireEvent.click(await box())
    await waitFor(async () => expect((await box()).checked).toBe(false))
    await hiddenAWhile()
    expect(hasToken()).toBe(false)
    off()
  })

  it('an unlock says whether a hidden page locks, and each one anew', async () => {
    const at = server(true)
    const off = installHiddenLock()
    await unlock('correct horse')
    await hiddenAWhile()
    expect(hasToken()).toBe(true)
    vi.useRealTimers()
    hide(false)
    at.long = false
    await unlock('correct horse')
    await hiddenAWhile()
    expect(hasToken()).toBe(false)
    off()
  })

  it.each([[404, { detail: 'Not Found' }], [200, {}]])('is not there where the server has no such setting: %s', async (status, body) => {
    vi.stubGlobal('fetch', vi.fn(async () => answer(status, body)))
    const { container } = render(<LockTimes />)
    await act(async () => {})
    expect(container.textContent).toBe('')
  })

  it('says why it could not be saved, and stays as it was', async () => {
    server(false)
    await unlock('correct horse')
    render(<LockTimes />)
    const found = await box()
    vi.stubGlobal('fetch', vi.fn(async () => answer(500, { detail: 'the disk is full' })))
    fireEvent.click(found)
    expect((await screen.findByRole('alert')).textContent).toBe('the disk is full')
    expect((await box()).checked).toBe(false)
    expect((await box()).disabled).toBe(false)
  })
})

it('LockNow locks this page, and is there only while it is unlocked', async () => {
  server(true)
  render(<LockNow />)
  expect(screen.queryByRole('button')).toBeNull()
  await act(() => unlock('correct horse'))
  fireEvent.click(screen.getByRole('button', { name: 'Lock now' }))
  expect(hasToken()).toBe(false)
  expect(screen.queryByRole('button')).toBeNull()
})
