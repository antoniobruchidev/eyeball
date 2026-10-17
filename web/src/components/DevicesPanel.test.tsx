import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import { DevicesPanel } from './DevicesPanel'
import type { Device, DeviceList } from '../types'

vi.mock('../lib/api')
afterEach(() => { cleanup(); vi.resetAllMocks() })

const phone: Device = {
  id: 'd1', name: 'Pixel 9', kind: 'tester', state: 'allowed', user_agent: '',
  first_ip: '10.0.0.9', last_ip: '10.0.0.10',
  created_at: '2026-10-17T10:00:00+00:00', last_seen: '2026-10-17T10:00:00+00:00',
}
const list: DeviceList = {
  devices: [phone], returns: [], tokens: { owner: true, tester: true, probe: false },
}
const now = Date.parse('2026-10-17T10:05:00+00:00')
const mount = (onConnectPhone = () => {}, onChanged = () => {}) =>
  render(<DevicesPanel list={list} now={now} onChanged={onChanged} onConnectPhone={onConnectPhone} />)

describe('DevicesPanel', () => {
  it('lists each device with its details', () => {
    mount()
    const row = screen.getByText('Pixel 9').closest('tr')!
    expect(row.textContent).toContain('tester')
    expect(row.textContent).toContain('allowed')
    expect(row.textContent).toContain('5 minutes ago')
    expect(row.textContent).toContain('10.0.0.9')
    expect(row.textContent).toContain('10.0.0.10')
  })

  it('forgets a device', async () => {
    vi.mocked(api.forgetDevice).mockResolvedValue()
    const onChanged = vi.fn()
    mount(() => {}, onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    await waitFor(() => expect(api.forgetDevice).toHaveBeenCalledWith('d1'))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('offers a rotate button per enabled kind only', () => {
    mount()
    expect(screen.getByRole('button', { name: 'Rotate owner token' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Rotate tester token' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Rotate probe token' })).toBeNull()
  })

  it('confirms before rotating, then shows the new token and login link', async () => {
    vi.mocked(api.rotateToken).mockResolvedValue({ kind: 'tester', token: 'new-tok' })
    const { container } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    expect(container.textContent).toContain(
      'Rotate the tester token? Everyone using it is signed out and its devices are forgotten.')
    expect(api.rotateToken).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    await waitFor(() => expect(container.textContent).toContain('new-tok'))
    expect(container.textContent).toContain(`${window.location.origin}/login?token=new-tok`)
    expect(screen.getByRole('button', { name: 'Copy' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Connect phone' })).toBeNull()
  })

  it('warns the phone needs the QR again when rotating the owner token, and offers Connect phone', async () => {
    vi.mocked(api.rotateToken).mockResolvedValue({ kind: 'owner', token: 'own-tok' })
    const onConnectPhone = vi.fn()
    const { container } = mount(onConnectPhone)
    fireEvent.click(screen.getByRole('button', { name: 'Rotate owner token' }))
    expect(container.textContent).toContain('Your phone will need the Connect phone QR code again.')
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    const connect = await screen.findByRole('button', { name: 'Connect phone' })
    fireEvent.click(connect)
    expect(onConnectPhone).toHaveBeenCalled()
  })

  it('cancelling the confirm rotates nothing', () => {
    mount()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(api.rotateToken).not.toHaveBeenCalled()
  })
})
