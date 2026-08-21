import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { debounce, decodeDown, encodeResize, peekOffset, wsUrl } from './terminal'

describe('decodeDown', () => {
  it('reads an exit frame', () => {
    const event = { data: JSON.stringify({ exit: { status: 3 } }) } as MessageEvent
    expect(decodeDown(event)).toEqual({ kind: 'exit', status: 3 })
  })

  it('passes binary through untouched', () => {
    const buffer = new ArrayBuffer(4)
    expect(decodeDown({ data: buffer } as MessageEvent)).toEqual({ kind: 'bytes', data: buffer })
  })

  it('ignores text that is not JSON rather than throwing', () => {
    expect(decodeDown({ data: 'not json' } as MessageEvent)).toEqual({ kind: 'ignored' })
  })
})

describe('encodeResize', () => {
  it('is the control frame the server parses', () => {
    expect(JSON.parse(encodeResize(100, 30))).toEqual({ resize: { cols: 100, rows: 30 } })
  })
})

describe('wsUrl', () => {
  it('follows the page protocol so https gives wss', () => {
    expect(wsUrl('abc', 'https://box.tailnet.ts.net:7317')).toBe(
      'wss://box.tailnet.ts.net:7317/api/terminal/ws?ticket=abc',
    )
    expect(wsUrl('a b', 'http://localhost:7317')).toBe(
      'ws://localhost:7317/api/terminal/ws?ticket=a%20b',
    )
  })
})

describe('debounce', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('fires once, with the last arguments', () => {
    const spy = vi.fn()
    const send = debounce(spy, 100)
    send(80, 24)
    send(100, 30)
    vi.advanceTimersByTime(99)
    expect(spy).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(spy).toHaveBeenCalledExactlyOnceWith(100, 30)
  })
})

describe('peekOffset', () => {
  it('scrolls the cursor row to the top of a one-row window', () => {
    expect(peekOffset(0, 17)).toBe(0)
    expect(peekOffset(12, 17)).toBe(-204)
  })

  it('never scrolls past the start', () => {
    expect(peekOffset(-3, 17)).toBe(0)
  })
})
