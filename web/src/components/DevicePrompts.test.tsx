import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import { DevicePrompts } from './DevicePrompts'
import type { Device } from '../types'
import { LockedError, UnlockError } from '../lib/terminalLock'

vi.mock('../lib/api')
afterEach(() => { cleanup(); vi.resetAllMocks() })

const pending: Device = {
  id: 'd1', name: 'Pixel 9', kind: 'tester', state: 'pending', user_agent: '',
  first_ip: '10.0.0.9', last_ip: '10.0.0.9',
  created_at: '2026-10-17T10:00:00+00:00', last_seen: '2026-10-17T10:00:00+00:00',
}
const now = Date.parse('2026-10-17T10:05:00+00:00')

describe('DevicePrompts', () => {
  it('says who wants in', () => {
    const { container } = render(<DevicePrompts devices={[pending]} now={now} onAnswered={() => {}} />)
    expect(container.textContent).toContain(
      'A new device wants in with the tester token: Pixel 9, from 10.0.0.9, 5 minutes ago.')
  })

  it('allows under the edited name', async () => {
    vi.mocked(api.allowDevice).mockResolvedValue({})
    const onAnswered = vi.fn()
    render(<DevicePrompts devices={[pending]} now={now} onAnswered={onAnswered} />)
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Ana phone' } })
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    await waitFor(() => expect(api.allowDevice).toHaveBeenCalledWith('d1', 'Ana phone'))
    await waitFor(() => expect(onAnswered).toHaveBeenCalled())
  })

  it('prefills the name field with the device name', () => {
    render(<DevicePrompts devices={[pending]} now={now} onAnswered={() => {}} />)
    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Pixel 9')
  })

  it('denies', async () => {
    vi.mocked(api.denyDevice).mockResolvedValue({})
    render(<DevicePrompts devices={[pending]} now={now} onAnswered={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
    await waitFor(() => expect(api.denyDevice).toHaveBeenCalledWith('d1'))
  })

  it('renders nothing when nobody is waiting', () => {
    const { container } = render(<DevicePrompts devices={[]} now={now} onAnswered={() => {}} />)
    expect(container.firstChild).toBeNull()
  })

  it('Allow hitting a lockout re-enables the buttons', async () => {
    vi.mocked(api.allowDevice)
      .mockRejectedValueOnce(new UnlockError('locked_out', 'out'))
      .mockResolvedValueOnce({})
    const onAnswered = vi.fn()
    render(<DevicePrompts devices={[pending]} now={now} onAnswered={onAnswered} />)
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    expect((await screen.findByRole('alert')).textContent).toContain('locked out')
    expect((screen.getByRole('button', { name: 'Allow' }) as HTMLButtonElement).disabled).toBe(false)
    expect((screen.getByRole('button', { name: 'Deny' }) as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    await waitFor(() => expect(api.allowDevice).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('a dismissed unlock prompt frees the row', async () => {
    vi.mocked(api.allowDevice).mockRejectedValue(new LockedError())
    render(<DevicePrompts devices={[pending]} now={now} onAnswered={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    await screen.findByLabelText('terminal password')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect((screen.getByRole('button', { name: 'Allow' }) as HTMLButtonElement).disabled).toBe(false)
  })
})
