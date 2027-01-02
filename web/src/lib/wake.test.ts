import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { onWake } from './wake'

const act = vi.fn()
let off: () => void
const sleep = (ms: number) => vi.setSystemTime(Date.now() + ms)
const hide = (hidden: boolean) => {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden })
  document.dispatchEvent(new Event('visibilitychange'))
}
beforeEach(() => { vi.useFakeTimers(); act.mockClear(); off = onWake(act) })
afterEach(() => { off(); hide(false); vi.useRealTimers() })

it('tells once of each sleep, and never without one', () => {
  vi.advanceTimersByTime(3_600_000)
  expect(act).not.toHaveBeenCalled()
  sleep(20_000)
  vi.advanceTimersByTime(5000)
  expect(act).toHaveBeenCalledTimes(1)
  sleep(3_600_000)
  vi.advanceTimersByTime(5000)
  expect(act).toHaveBeenCalledTimes(2)
})

it('notices a sleep while the page is hidden', () => {
  hide(true)
  sleep(20_000)
  vi.advanceTimersByTime(1000)
  expect(act).toHaveBeenCalledTimes(1)
})

it('does not take a slowed hidden page for a sleep', () => {
  hide(true)
  const now = vi.spyOn(performance, 'now')
  const own = performance.now()
  sleep(60_000)
  now.mockReturnValue(own + 60_000)
  vi.advanceTimersByTime(1000)
  now.mockRestore()
  expect(act).not.toHaveBeenCalled()
})

it('comes before the key that woke the page', () => {
  const typed = vi.fn()
  window.addEventListener('keydown', typed)
  sleep(60_000)
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }))
  expect(act).toHaveBeenCalledTimes(1)
  expect(typed).not.toHaveBeenCalled()
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'b' }))
  expect(typed).toHaveBeenCalledTimes(1)
  window.removeEventListener('keydown', typed)
})
