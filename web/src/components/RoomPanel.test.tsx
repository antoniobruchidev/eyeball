import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

describe('Dock room badge', () => {
  it('shows the unread count', () => {
    render(<Dock items={[{ id: 'room', title: 'Room', badge: 3 }]} open={[]} onActivate={() => {}} />)
    expect(screen.getByText('3').className).toContain('dock-badge')
  })
})
