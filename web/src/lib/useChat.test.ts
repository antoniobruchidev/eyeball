import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from './chatApi'
import type { ChatFrame } from './chatApi'
import type { ChatViewState } from './chatState'
import * as lockLib from './terminalLock'
import { useChat } from './useChat'

vi.mock('./chatApi', async original => ({
  ...(await original<typeof api>()), chatTicket: vi.fn(), openChatSocket: vi.fn(), earlier: vi.fn(),
}))

class FakeSocket {
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  close = vi.fn()
  gives(frame: ChatFrame) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
  drops(code = 1006) { act(() => this.onclose?.({ code })) }
}
let sockets: FakeSocket[]
let tickets: number
let views: Map<string, ChatViewState>
const ticket = vi.mocked(api.chatTicket)

const snapshot = (id = 'r', earlier = false): ChatFrame => ({
  f: 'snapshot', earlier, items: [{ id, t: 'reply', text: 'hi', done: true }],
  state: {
    id: 'c_1', agent: 'claude', session_id: null, title: '', branch: null, status: 'idle', mode: null, modes: [], model: null,
    models: [], commands: [], queue: [], background: [], handoffs: [], reason: null,
  },
})
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

beforeEach(() => {
  vi.useFakeTimers()
  sockets = []
  tickets = 0
  views = new Map()
  ticket.mockReset().mockImplementation(async () => `t${++tickets}`)
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(() => {
    const socket = new FakeSocket()
    sockets.push(socket)
    return socket as unknown as WebSocket
  })
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('useChat', () => {
  it('is connected once the snapshot is there, and follows what comes after', async () => {
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(0)
    expect(api.openChatSocket).toHaveBeenCalledWith('t1')
    expect(result.current.connected).toBe(false)
    sockets[0].gives(snapshot())
    expect(result.current.connected).toBe(true)
    sockets[0].gives({ f: 'piece', id: 'r', text: '!' })
    expect(result.current.view.items[0]).toMatchObject({ text: 'hi!' })
  })

  it('comes back after 1, 2, 5, then every 5 seconds, each time with a new ticket', async () => {
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(0)
    sockets[0].gives(snapshot())
    let opened = 1
    for (const seconds of [1, 2, 5, 5, 5]) {
      sockets.at(-1)!.drops(opened === 1 ? 1013 : 1006)
      expect(result.current.connected).toBe(false)
      expect(result.current.view.items).toHaveLength(1)
      await wait(seconds * 1000 - 1)
      expect(sockets).toHaveLength(opened)
      await wait(1)
      opened += 1
      expect(sockets).toHaveLength(opened)
      expect(api.openChatSocket).toHaveBeenLastCalledWith(`t${opened}`)
    }
    sockets.at(-1)!.gives(snapshot())
    sockets.at(-1)!.drops()
    await wait(1000)
    expect(sockets).toHaveLength(opened + 1)
  })

  it('tries again when no ticket could be had', async () => {
    ticket.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    renderHook(() => useChat('c_1', views))
    await wait(999)
    expect(sockets).toHaveLength(0)
    await wait(1)
    expect(sockets).toHaveLength(1)
  })

  it('locks on 4002 instead of coming back', async () => {
    const lock = vi.spyOn(lockLib, 'lock')
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(0)
    sockets[0].gives(snapshot())
    sockets[0].drops(4002)
    expect(lock).toHaveBeenCalledOnce()
    expect(result.current.connected).toBe(false)
    await wait(60_000)
    expect(ticket).toHaveBeenCalledTimes(1)
  })

  it('stops when the ticket is refused as locked', async () => {
    ticket.mockRejectedValue(new lockLib.LockedError())
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(60_000)
    expect(ticket).toHaveBeenCalledTimes(1)
    expect(result.current.gone).toBe(false)
  })

  it('knows a chat is gone when there is no ticket for it, and keeps what was said', async () => {
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(0)
    sockets[0].gives(snapshot())
    ticket.mockRejectedValue(new api.GoneError('There is no such chat.'))
    sockets[0].drops(1013)
    await wait(1000)
    expect(result.current.gone).toBe(true)
    expect(result.current.view.items).toHaveLength(1)
    await wait(60_000)
    expect(ticket).toHaveBeenCalledTimes(2)
  })

  it('leaves no socket or timer behind when its tab goes away', async () => {
    const open = renderHook(() => useChat('c_1', views))
    await wait(0)
    open.unmount()
    expect(sockets[0].close).toHaveBeenCalled()
    sockets[0].drops()

    const asking = renderHook(() => useChat('c_1', views))
    asking.unmount()
    await wait(60_000)
    expect(sockets).toHaveLength(1)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('gives earlier messages as a change to make, by the oldest reply', async () => {
    const { result } = renderHook(() => useChat('c_1', views))
    await wait(0)
    sockets[0].gives(snapshot('r1', true))
    vi.mocked(api.earlier).mockResolvedValue(
      { items: [{ id: 'r0', t: 'reply', text: 'before', done: true }], earlier: false })
    let add = () => {}
    await act(async () => { add = await result.current.loadEarlier() })
    expect(api.earlier).toHaveBeenCalledWith('c_1', 'r1')
    expect(result.current.view.items).toHaveLength(1)
    act(() => add())
    expect(result.current.view.items.map(item => item.id)).toEqual(['r0', 'r1'])
    expect(result.current.view.earlier).toBe(false)
  })
})
