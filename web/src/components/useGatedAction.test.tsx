import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LockedError, unlock, UnlockError } from '../lib/terminalLock'
import { useGatedAction } from './useGatedAction'

vi.mock('../lib/terminalLock', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/terminalLock')>()),
  unlock: vi.fn(),
}))
afterEach(() => { cleanup(); vi.resetAllMocks() })

// Stands in for the Connect phone button: an action, its result, its error.
function Harness({ action, onResult, onError }: {
  action: () => Promise<string>
  onResult: (v: string) => void
  onError: (e: unknown) => void
}) {
  const { run, prompt } = useGatedAction()
  return (
    <div>
      <button type="button" onClick={() => run(action, onResult, onError)}>go</button>
      {prompt}
    </div>
  )
}

describe('useGatedAction', () => {
  it('Connect phone: a locked refusal prompts, then retries the link fetch once', async () => {
    const action = vi.fn()
      .mockRejectedValueOnce(new LockedError())
      .mockResolvedValueOnce('link')
    vi.mocked(unlock).mockResolvedValue()
    const onResult = vi.fn()
    render(<Harness action={action} onResult={onResult} onError={vi.fn()} />)
    fireEvent.click(screen.getByText('go'))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(onResult).toHaveBeenCalledWith('link'))
    expect(action).toHaveBeenCalledTimes(2)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('a second locked refusal after unlocking is an error, not another prompt', async () => {
    const action = vi.fn().mockRejectedValue(new LockedError('still locked'))
    vi.mocked(unlock).mockResolvedValue()
    const onError = vi.fn()
    render(<Harness action={action} onResult={vi.fn()} onError={onError} />)
    fireEvent.click(screen.getByText('go'))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(onError).toHaveBeenCalled())
    expect(action).toHaveBeenCalledTimes(2)
  })

  it('a lockout shows the message and no password field', async () => {
    const action = vi.fn().mockRejectedValue(new UnlockError('locked_out', 'x'))
    render(<Harness action={action} onResult={vi.fn()} onError={vi.fn()} />)
    fireEvent.click(screen.getByText('go'))
    expect((await screen.findByRole('alert')).textContent).toContain('locked out')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('loopback: no refusal, no prompt', async () => {
    const onResult = vi.fn()
    render(<Harness action={() => Promise.resolve('ok')} onResult={onResult} onError={vi.fn()} />)
    fireEvent.click(screen.getByText('go'))
    await waitFor(() => expect(onResult).toHaveBeenCalledWith('ok'))
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })
})
