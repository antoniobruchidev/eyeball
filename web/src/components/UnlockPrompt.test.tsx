import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { UnlockPrompt } from './UnlockPrompt'
import { lock } from '../lib/terminalLock'

const reply = (status: number, body: unknown) =>
  vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }))

afterEach(() => { lock(); vi.unstubAllGlobals() })

function submit(password: string) {
  fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
}

describe('UnlockPrompt', () => {
  it('calls onUnlocked after a good password', async () => {
    vi.stubGlobal('fetch', reply(200, { token: 't', expires_in: 600 }))
    const done = vi.fn()
    render(<UnlockPrompt onUnlocked={done} />)
    submit('correct horse')
    await waitFor(() => expect(done).toHaveBeenCalled())
  })

  it('says how many tries are left and clears the field', async () => {
    vi.stubGlobal('fetch', reply(403, { detail: 'wrong password', remaining: 2 }))
    const done = vi.fn()
    render(<UnlockPrompt onUnlocked={done} />)
    submit('nope')
    expect((await screen.findByRole('alert')).textContent).toContain('2 tries left')
    expect((screen.getByLabelText('terminal password') as HTMLInputElement).value).toBe('')
    expect(done).not.toHaveBeenCalled()
  })

  it('explains a lockout and a host-wide block', async () => {
    vi.stubGlobal('fetch', reply(423, { detail: 'x', locked_out: true }))
    const { unmount } = render(<UnlockPrompt onUnlocked={() => {}} />)
    submit('a')
    expect((await screen.findByRole('alert')).textContent).toContain('locked out')
    unmount()
    vi.stubGlobal('fetch', reply(429, { detail: 'x' }))
    render(<UnlockPrompt onUnlocked={() => {}} />)
    submit('a')
    expect((await screen.findByRole('alert')).textContent).toContain('Too many wrong passwords')
  })

  it('shows the exact set-a-password message for no_password', () => {
    render(<UnlockPrompt onUnlocked={() => {}} noPassword />)
    expect(screen.getByRole('alert').textContent).toBe(
      'Set a terminal password on the host with `eyeball terminal-password`. Remote devices need it to use the '
      + 'terminal, approve devices, connect a phone, rotate tokens, control services and open environment files.')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })
})
