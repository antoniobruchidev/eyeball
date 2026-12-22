import { useState } from 'react'
import { unlock, UnlockError } from '../lib/terminalLock'

export const NO_PASSWORD_MESSAGE =
  'Set a terminal password on the host with `eyeball terminal-password`. Remote devices need it to use the ' +
  'terminal, approve devices, connect a phone, rotate tokens, control services and open environment files.'

export function errorCopy(e: unknown): string {
  if (!(e instanceof UnlockError)) return e instanceof Error ? e.message : 'could not unlock'
  switch (e.kind) {
    case 'wrong':
      return e.remaining === undefined
        ? 'Wrong password.'
        : `Wrong password. ${e.remaining} ${e.remaining === 1 ? 'try' : 'tries'} left on this device.`
    case 'locked_out':
      return 'This device is locked out of the terminal. Clear it on the host or from another unlocked device.'
    case 'blocked':
      return 'Too many wrong passwords on this host. Try again later.'
    case 'no_password':
      return NO_PASSWORD_MESSAGE
  }
}

/** Asks for the terminal password. `noPassword` is what `/api/config`
 * already says, so the dead end is shown without a pointless attempt. */
export function UnlockPrompt({ onUnlocked, onFailed, noPassword = false }: {
  onUnlocked: () => void
  /** After a wrong attempt: a host-side count may have changed. */
  onFailed?: () => void
  noPassword?: boolean
}) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (noPassword) return <p className="terminal-error" role="alert">{NO_PASSWORD_MESSAGE}</p>

  const submit = async () => {
    if (busy || password === '') return
    setBusy(true)
    try {
      await unlock(password)
      setPassword('')
      setError(null)
      onUnlocked()
    } catch (e) {
      setPassword('')
      setError(errorCopy(e))
      onFailed?.()
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="terminal-unlock" onSubmit={event => { event.preventDefault(); void submit() }}>
      <input
        type="password"
        autoComplete="off"
        aria-label="terminal password"
        placeholder="terminal password"
        value={password}
        onChange={event => setPassword(event.target.value)}
      />
      <button type="submit" disabled={busy || password === ''}>Unlock</button>
      {error && <p className="terminal-error" role="alert">{error}</p>}
    </form>
  )
}
