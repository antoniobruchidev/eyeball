import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { hasToken, lock, unlock } from './terminalLock'
import {
  closeSession,
  debounce,
  decodeDown,
  encodeResize,
  listSessions,
  openSession,
  openSessionWith,
  peekOffset,
  sendIfOpen,
  ticketFor,
  wsUrl,
} from './terminal'

/** Capture one fetch call. Mirrors `lib/api.test.ts`'s harness: the module
 * talks to the network and nothing else, so a stubbed global is enough. */
function stubFetch(response: unknown) {
  const calls: { url: string; init: RequestInit }[] = []
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return Promise.resolve({ ok: true, json: () => Promise.resolve(response) } as Response)
  })
  return calls
}

afterEach(() => vi.unstubAllGlobals())

const session = {
  id: 'abc123',
  created_at: '2026-08-21T00:00:00Z',
  exited: false,
  exit_status: null,
  clients: 0,
}

describe('openSession', () => {
  it('POSTs with the dashboard header and returns the session unwrapped', async () => {
    const calls = stubFetch(session)
    await expect(openSession()).resolves.toEqual(session)
    expect(calls[0].url).toBe('/api/terminal/sessions')
    expect(calls[0].init.method).toBe('POST')
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

describe('listSessions', () => {
  it('GETs with the dashboard header and unwraps the sessions array', async () => {
    const calls = stubFetch({ sessions: [session] })
    await expect(listSessions()).resolves.toEqual([session])
    expect(calls[0].url).toBe('/api/terminal/sessions')
    expect(calls[0].init.method).toBeUndefined() // GET is the fetch default
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

describe('closeSession', () => {
  it('DELETEs the session by id with the dashboard header', async () => {
    const calls = stubFetch({})
    await closeSession('abc123')
    expect(calls[0].url).toBe('/api/terminal/sessions/abc123')
    expect(calls[0].init.method).toBe('DELETE')
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

describe('ticketFor', () => {
  it('POSTs to the ticket route and returns the bare ticket string, not the envelope', async () => {
    const calls = stubFetch({ ticket: 't-xyz', expires_in: 10 })
    await expect(ticketFor('abc123')).resolves.toBe('t-xyz')
    expect(calls[0].url).toBe('/api/terminal/sessions/abc123/ticket')
    expect(calls[0].init.method).toBe('POST')
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})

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

  // A WebSocket's default binaryType is 'blob'; a Blob here means the socket
  // was not opened through `openSocket` (which sets binaryType to
  // 'arraybuffer'). That's a wiring bug, not a frame — ignore it rather than
  // mislabel a Blob as bytes.
  it('ignores a Blob rather than mislabelling it as bytes', () => {
    const blob = new Blob(['hi'])
    expect(decodeDown({ data: blob } as MessageEvent)).toEqual({ kind: 'ignored' })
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

  it('never fires a cancelled call', () => {
    const spy = vi.fn()
    const send = debounce(spy, 100)
    send(80, 24)
    send.cancel()
    vi.advanceTimersByTime(200)
    expect(spy).not.toHaveBeenCalled()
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

describe('sendIfOpen', () => {
  const fakeSocket = (readyState: number) => ({
    readyState,
    send: vi.fn(),
  }) as unknown as WebSocket

  it('sends once the socket is open', () => {
    const socket = fakeSocket(WebSocket.OPEN)
    expect(sendIfOpen(socket, 'hello')).toBe(true)
    expect(socket.send).toHaveBeenCalledExactlyOnceWith('hello')
  })

  it('drops a frame typed during the handshake rather than throwing', () => {
    // A real CONNECTING socket throws InvalidStateError here, and the
    // drawer assigns socketRef before onopen — so on a phone over a
    // tunnel this window is hundreds of milliseconds of live typing.
    const socket = fakeSocket(WebSocket.CONNECTING)
    expect(sendIfOpen(socket, 'typed too early')).toBe(false)
    expect(socket.send).not.toHaveBeenCalled()
  })

  it('drops a frame aimed at a closing or absent socket', () => {
    const socket = fakeSocket(WebSocket.CLOSING)
    expect(sendIfOpen(socket, 'x')).toBe(false)
    expect(socket.send).not.toHaveBeenCalled()
    expect(sendIfOpen(null, 'x')).toBe(false)
    expect(sendIfOpen(undefined, 'x')).toBe(false)
  })
})

describe('openSessionWith', () => {
  class FakeSocket {
    static OPEN = 1
    static last: FakeSocket
    readyState = 1
    binaryType = ''
    sent: string[] = []
    closed = false
    onopen?: () => void
    onmessage?: (event: object) => void
    onclose?: () => void
    constructor() { FakeSocket.last = this }
    send(data: Uint8Array) { this.sent.push(new TextDecoder().decode(data)) }
    close() { this.closed = true }
  }
  const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms)
  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('WebSocket', FakeSocket)
    vi.stubGlobal('fetch', async (url: string) => new Response(JSON.stringify(
      url.endsWith('/ticket') ? { ticket: 't' } : session)))
  })
  afterEach(() => vi.useRealTimers())

  const says = () => FakeSocket.last.onmessage?.({ data: new ArrayBuffer(1) })

  it('types the command once the new shell has said something and is silent, and leaves', async () => {
    const opened = openSessionWith('claude')
    await wait(0)
    const socket = FakeSocket.last
    socket.onopen!()
    await wait(2000)
    expect(socket.sent).toEqual([])  // a slow shell has not said anything yet
    says()
    await wait(200)
    says()
    await wait(200)
    expect(socket.sent).toEqual([])
    await wait(100)
    expect(socket.sent).toEqual(['claude\r'])
    await wait(300)
    await expect(opened).resolves.toEqual({ id: 'abc123', typed: true })
    expect(socket.closed).toBe(true)
  })

  it.each(['says nothing', 'goes on printing'])('types nothing into a shell that %s for 3 seconds', async how => {
    const opened = openSessionWith('claude')
    await wait(0)
    FakeSocket.last.onopen!()
    for (let i = 0; i < 31; i += 1) {
      if (how === 'goes on printing') says()
      await wait(100)
    }
    await expect(opened).resolves.toEqual({ id: 'abc123', typed: false })
    await wait(1000)
    expect(FakeSocket.last.sent).toEqual([])
    expect(FakeSocket.last.closed).toBe(true)
  })

  it.each(['closes', 'never opens'])('says that nothing was typed if the connection %s', async how => {
    const opened = openSessionWith('claude')
    await wait(0)
    if (how === 'closes') FakeSocket.last.onclose!()
    await wait(10_000)
    await expect(opened).resolves.toEqual({ id: 'abc123', typed: false })
    expect(FakeSocket.last.sent).toEqual([])
  })
})

describe('a late answer that the terminal is locked', () => {
  afterEach(() => { lock(); vi.unstubAllGlobals() })
  const says = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

  it('does not take away a newer unlock', async () => {
    let answer!: (r: Response) => void
    let n = 0
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (url.endsWith('/unlock')) return says({ token: `t${n += 1}` })
      if (url.endsWith('/ticket')) return new Promise<Response>(r => { answer = r })
      return says({})
    }))
    await unlock('pw')
    const late = ticketFor('s1').catch(e => e)
    lock()
    await unlock('pw')
    answer(says({ locked: true, detail: 'locked' }, 403))
    expect(await late).toBeInstanceOf(Error)
    expect(hasToken()).toBe(true)

    const now = ticketFor('s1').catch(e => e)
    answer(says({ locked: true, detail: 'locked' }, 403))
    await now
    expect(hasToken()).toBe(false)
  })
})
