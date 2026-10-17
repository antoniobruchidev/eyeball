import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import { RoomPanel } from './RoomPanel'
import { Dock } from './Dock'
import type { RoomMessage } from '../types'

vi.mock('../lib/api')
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals() })

const msg = (id: number, over: Partial<RoomMessage> = {}): RoomMessage => ({
  id, created_at: new Date().toISOString(),
  sender: { id: 'o', name: 'Owner device', kind: 'owner' }, mine: false, body: `hello ${id}`,
  audio: false, duration_ms: null, secret: false, deleted: false, ...over,
})
const page = (messages: RoomMessage[]) => ({ messages, unread: 0, cleared_through: 0 })

beforeEach(() => {
  vi.mocked(api.sendRoomMessage).mockResolvedValue({})
  vi.mocked(api.markRoomRead).mockResolvedValue()
  vi.mocked(api.deleteRoomMessage).mockResolvedValue()
  vi.mocked(api.clearRoom).mockResolvedValue()
})

const mount = (isTester: boolean, messages: RoomMessage[], tick = 0) => {
  vi.mocked(api.fetchRoom).mockResolvedValue(page(messages))
  return render(<RoomPanel isTester={isTester} active tick={tick} onRead={() => {}} />)
}

describe('RoomPanel', () => {
  it('shows names by viewer and renders newest last', async () => {
    mount(true, [msg(1), msg(2, { mine: true })])
    await screen.findByText('hello 1')
    expect(screen.getByText('Owner')).toBeTruthy()
    expect(screen.getByText('You')).toBeTruthy()
    const bodies = screen.getAllByText(/^hello/).map(e => e.textContent)
    expect(bodies).toEqual(['hello 1', 'hello 2'])
  })

  it('blurs a secret message until it is clicked', async () => {
    const { container } = mount(true, [msg(1, { secret: true, body: 'the code' })])
    const reveal = await screen.findByText('Secret, tap to show')
    expect(container.querySelector('.room-blur')).toBeTruthy()
    fireEvent.click(reveal)
    expect(container.querySelector('.room-blur')).toBeNull()
    expect(screen.queryByText('Secret, tap to show')).toBeNull()
  })

  it('lets a tester delete only their own messages', async () => {
    mount(true, [msg(1), msg(2, { mine: true })])
    await screen.findByText('hello 1')
    expect(screen.getAllByText('Delete for everyone')).toHaveLength(1)
    expect(screen.queryByText('Clear room')).toBeNull()
  })

  it('lets the owner delete any message and clear the room', async () => {
    vi.stubGlobal('confirm', vi.fn(() => true))
    mount(false, [msg(1), msg(2, { mine: true })])
    await screen.findByText('hello 1')
    expect(screen.getAllByText('Delete for everyone')).toHaveLength(2)
    fireEvent.click(screen.getByText('Clear room'))
    expect(confirm).toHaveBeenCalledWith('Clear every message and voice note?')
    await waitFor(() => expect(api.clearRoom).toHaveBeenCalled())
  })

  it('confirms before deleting, then calls the API', async () => {
    const ask = vi.fn(() => true)
    vi.stubGlobal('confirm', ask)
    mount(false, [msg(5)])
    fireEvent.click(await screen.findByText('Delete for everyone'))
    expect(ask).toHaveBeenCalled()
    await waitFor(() => expect(api.deleteRoomMessage).toHaveBeenCalledWith(5))
  })

  it('reveals a hidden secret voice note', async () => {
    const { container } = mount(true, [msg(8, { audio: true, secret: true, body: '', duration_ms: 3000 })])
    expect(container.querySelector('audio')).toBeNull()
    fireEvent.click(await screen.findByText('Secret, tap to show'))
    expect(container.querySelector('audio')).toBeTruthy()
  })


  it('sends with the secret flag on Enter', async () => {
    mount(false, [])
    const box = await screen.findByLabelText('Message')
    fireEvent.click(screen.getByLabelText('Secret'))
    fireEvent.change(box, { target: { value: 'psst' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(api.sendRoomMessage).toHaveBeenCalledWith('psst', true))
  })

  it('does not send on Shift+Enter', async () => {
    mount(false, [])
    const box = await screen.findByLabelText('Message')
    fireEvent.change(box, { target: { value: 'a' } })
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true })
    expect(api.sendRoomMessage).not.toHaveBeenCalled()
  })

  it('disables recording when audio/mp4 is unsupported', async () => {
    mount(false, [])
    await screen.findByLabelText('Message')
    const record = screen.getByText('Record') as HTMLButtonElement
    expect(record.disabled).toBe(true)
    expect(record.title).toBe("This browser can't record voice notes the phone can play.")
  })

  it('marks the newest message read when open and visible', async () => {
    mount(true, [msg(1), msg(4)])
    await waitFor(() => expect(api.markRoomRead).toHaveBeenCalledWith(4))
  })

  it('plays a voice note from the audio route', async () => {
    const { container } = mount(true, [msg(7, { audio: true, body: '', duration_ms: 65_000 })])
    await screen.findByText('1:05')
    expect(container.querySelector('audio')!.getAttribute('src')).toBe('/api/room/messages/7/audio')
  })
})

describe('RoomPanel recording', () => {
  let getUserMedia: ReturnType<typeof vi.fn>
  let stopTrack: ReturnType<typeof vi.fn>
  let recorders: { stop: ReturnType<typeof vi.fn> }[]
  beforeEach(() => {
    stopTrack = vi.fn()
    recorders = []
    getUserMedia = vi.fn(() => new Promise(r => setTimeout(() => r({ getTracks: () => [{ stop: stopTrack }] }), 10)))
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
    class FakeRecorder {
      static isTypeSupported = () => true
      ondataavailable: unknown; onstop: (() => void) | null = null; onerror: unknown
      stop = vi.fn(() => { this.onstop?.() })
      start = vi.fn()
      constructor() { recorders.push(this) }
    }
    vi.stubGlobal('MediaRecorder', FakeRecorder)
    vi.mocked(api.sendRoomVoice).mockResolvedValue({})
  })

  it('opens one stream for two rapid clicks', async () => {
    mount(false, [])
    const record = await screen.findByText('Record')
    fireEvent.click(record)
    fireEvent.click(record)
    await screen.findByText(/^Stop/)
    expect(getUserMedia).toHaveBeenCalledTimes(1)
  })

  it('stops the tracks on unmount', async () => {
    const { unmount } = mount(false, [])
    fireEvent.click(await screen.findByText('Record'))
    await screen.findByText(/^Stop/)
    unmount()
    expect(stopTrack).toHaveBeenCalled()
  })

  it('stops by itself at 120 seconds', async () => {
    mount(false, [])
    const record = await screen.findByText('Record')
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout', 'Date'] })
    try {
      fireEvent.click(record)
      await act(async () => { await vi.advanceTimersByTimeAsync(20) })
      expect(recorders).toHaveLength(1)
      await act(async () => { await vi.advanceTimersByTimeAsync(121_000) })
    } finally { vi.useRealTimers() }
    expect(recorders[0].stop).toHaveBeenCalled()
    await waitFor(() => expect(api.sendRoomVoice).toHaveBeenCalled())
  })

  it('queues a finished note behind a text send that is still in flight', async () => {
    let finishText!: () => void
    vi.mocked(api.sendRoomMessage).mockReturnValue(new Promise(r => { finishText = () => r({}) }))
    mount(false, [])
    fireEvent.click(await screen.findByText('Record'))
    const stop = await screen.findByText(/^Stop/)
    const box = screen.getByLabelText('Message')
    fireEvent.change(box, { target: { value: 'typed' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(api.sendRoomMessage).toHaveBeenCalledWith('typed', false))
    fireEvent.click(stop)
    await act(async () => { await Promise.resolve() })
    // Not dropped, and not sent alongside: it waits for the text to land.
    expect(api.sendRoomVoice).not.toHaveBeenCalled()
    await act(async () => { finishText() })
    await waitFor(() => expect(api.sendRoomVoice).toHaveBeenCalledTimes(1))
  })
})

describe('Dock room badge', () => {
  it('shows the unread count', () => {
    render(<Dock items={[{ id: 'room', title: 'Room', badge: 3 }]} open={[]} onActivate={() => {}} />)
    expect(screen.getByText('3').className).toContain('dock-badge')
  })
})
