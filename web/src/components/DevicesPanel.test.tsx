import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import { DevicesPanel } from './DevicesPanel'
import type { Device, DeviceList } from '../types'
import * as lockLib from '../lib/terminalLock'

vi.mock('../lib/api')
vi.mock('../lib/terminalLock', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/terminalLock')>()),
  unlock: vi.fn(),
}))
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

  it('says how many repos one entry stands for, when more than one', () => {
    const mountWith = (count?: number) => render(
      <DevicesPanel list={{ ...list, devices: [{ ...phone, count }] }} now={now}
        onChanged={() => {}} onConnectPhone={() => {}} />)
    const nameCell = () => screen.getByText('Pixel 9').closest('td')!.textContent
    mountWith(10)
    expect(nameCell()).toBe('Pixel 9 10 repos')
    for (const count of [1, undefined]) {
      cleanup()
      mountWith(count)
      expect(nameCell()).toBe('Pixel 9')
    }
  })

  it('forgets a device', async () => {
    vi.mocked(api.forgetDevice).mockResolvedValue()
    const onChanged = vi.fn()
    mount(() => {}, onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    await waitFor(() => expect(api.forgetDevice).toHaveBeenCalledWith('d1'))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  describe('Forget on an allowed owner device', () => {
    const owner = (over: Partial<Device> = {}): Device => ({ ...phone, kind: 'owner', ...over })
    const panel = (...devices: Device[]) => (
      <DevicesPanel list={{ ...list, devices }} now={now} onChanged={() => {}} onConnectPhone={() => {}} />)
    const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
    let clock = 0
    beforeEach(() => { clock = 1000; vi.spyOn(performance, 'now').mockImplementation(() => clock) })
    afterEach(() => { vi.restoreAllMocks() })
    const settle = () => { clock += 500 }

    it('asks first, by name, and takes no hurried click', async () => {
      vi.mocked(api.forgetDevice).mockResolvedValue()
      render(panel(owner()))
      press('Forget')
      const question = screen.getByRole('group', { name: 'Forget Pixel 9?' })
      expect(question.textContent).toContain('every repo on this machine')
      expect(question.textContent).not.toContain('this browser')
      expect(document.activeElement).toBe(question)
      press('Forget Pixel 9')
      expect(api.forgetDevice).not.toHaveBeenCalled()
      settle()
      press('Forget Pixel 9')
      expect(api.forgetDevice).toHaveBeenCalledWith('d1')
      await waitFor(() => expect(screen.queryByRole('group', { name: /^Forget/ })).toBeNull())
    })

    it('can be cancelled', () => {
      render(panel(owner()))
      press('Forget')
      press('Cancel')
      expect(screen.queryByRole('group')).toBeNull()
      expect(api.forgetDevice).not.toHaveBeenCalled()
    })

    it('marks the device in use and says that it signs this browser out', () => {
      render(panel(owner({ this_device: true }), owner({ id: 'd2', name: 'Tablet', this_device: false })))
      expect(screen.getByText('Pixel 9').closest('td')!.textContent).toBe('Pixel 9 this device')
      expect(screen.getByText('Tablet').closest('td')!.textContent).toBe('Tablet')
      fireEvent.click(screen.getAllByRole('button', { name: 'Forget' })[0])
      const said = screen.getByRole('group').textContent
      expect(said).toContain('signs this browser out')
      expect(said).toContain('approved again')
    })

    it('stays with its device when the rows move, and waits again', () => {
      vi.mocked(api.forgetDevice).mockResolvedValue()
      const { rerender } = render(panel(owner()))
      press('Forget')
      settle()
      // A newer record of the same phone now stands for both.
      rerender(panel(owner({ id: 'd8', name: 'Laptop' }), owner({ id: 'd9', ids: ['d9', 'd1'], count: 2 })))
      expect(screen.getByRole('group', { name: 'Forget Pixel 9?' })).toBeTruthy()
      press('Forget Pixel 9')
      expect(api.forgetDevice).not.toHaveBeenCalled()
      settle()
      press('Forget Pixel 9')
      expect(api.forgetDevice).toHaveBeenCalledWith('d1')
    })

    it('goes away with its device', () => {
      const { rerender } = render(panel(owner()))
      press('Forget')
      rerender(panel(owner({ id: 'd2', name: 'Laptop' })))
      expect(screen.queryByRole('group')).toBeNull()
      rerender(panel(owner()))
      expect(screen.queryByRole('group')).toBeNull()
    })

    it.each(['pending', 'denied'] as const)('is not asked about a %s one', state => {
      vi.mocked(api.forgetDevice).mockResolvedValue()
      render(panel(owner({ state })))
      press('Forget')
      expect(api.forgetDevice).toHaveBeenCalledWith('d1')
    })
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

  it('a locked refusal on Rotate asks for the password, then retries once', async () => {
    vi.mocked(api.rotateToken)
      .mockRejectedValueOnce(new lockLib.LockedError())
      .mockResolvedValueOnce({ kind: 'tester', token: 'new-tok' })
    vi.mocked(lockLib.unlock).mockResolvedValue()
    const { container } = mount()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(container.textContent).toContain('new-tok'))
    expect(lockLib.unlock).toHaveBeenCalledWith('pw')
    expect(api.rotateToken).toHaveBeenCalledTimes(2)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('a lockout on Rotate shows the locked-out message, not a password prompt', async () => {
    vi.mocked(api.rotateToken).mockRejectedValue(new lockLib.UnlockError('locked_out', 'locked out'))
    const onChanged = vi.fn()
    mount(() => {}, onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    expect((await screen.findByRole('alert')).textContent).toContain('locked out of the terminal')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect(onChanged).toHaveBeenCalled()
  })

  it('refetches the list after a wrong password', async () => {
    vi.mocked(api.rotateToken).mockRejectedValue(new lockLib.LockedError())
    vi.mocked(lockLib.unlock).mockRejectedValue(new lockLib.UnlockError('wrong', 'no', 2))
    const onChanged = vi.fn()
    mount(() => {}, onChanged)
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    onChanged.mockClear()
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'bad' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('shows Locked out and Clear lockout only on a locked-out row', async () => {
    vi.mocked(api.clearLockout).mockResolvedValue()
    const onChanged = vi.fn()
    const other: Device = { ...phone, id: 'd2', name: 'Tablet' }
    const out: Device = { ...phone, locked_out: true }
    render(<DevicesPanel list={{ ...list, devices: [out, other] }} now={now}
      onChanged={onChanged} onConnectPhone={() => {}} />)
    expect(screen.getByText('Pixel 9').closest('tr')!.textContent).toContain('Locked out')
    expect(screen.getByText('Tablet').closest('tr')!.textContent).not.toContain('Locked out')
    expect(screen.getAllByRole('button', { name: 'Clear lockout' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Clear lockout' }))
    await waitFor(() => expect(api.clearLockout).toHaveBeenCalledWith('d1'))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('an unlocked or loopback rotate shows no prompt', async () => {
    vi.mocked(api.rotateToken).mockResolvedValue({ kind: 'tester', token: 't' })
    mount()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate tester token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    await screen.findByText('Done')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })
})
