import { useCallback, useState, type ReactNode } from 'react'
import { LockedError, UnlockError } from '../lib/terminalLock'
import { errorCopy, UnlockPrompt } from './UnlockPrompt'

type Gate = 'locked' | 'locked_out'

/** Runs actions the server gates behind the terminal lock. A refusal for
 * want of an unlock shows the password prompt and, once typed, runs the
 * action again (once); a lockout shows its message, as no password helps.
 * `onAttempt` fires after any refusal or wrong password, because a lockout
 * does not change the devices stream and the list must be refetched. */
export function useGatedAction(onAttempt?: () => void) {
  const [gate, setGate] = useState<Gate | null>(null)
  const [retry, setRetry] = useState<(() => void) | null>(null)

  const run = useCallback(<T,>(
    action: () => Promise<T>,
    onResult: (value: T) => void,
    onError: (e: unknown) => void,
    retrying = false,
  ) => {
    action().then(
      value => { setGate(null); setRetry(null); onResult(value) },
      (e: unknown) => {
        if (e instanceof LockedError && !retrying) {
          setGate('locked')
          setRetry(() => () => { setGate(null); run(action, onResult, onError, true) })
          onAttempt?.()
        } else if (e instanceof UnlockError && e.kind === 'locked_out') {
          setGate('locked_out')
          setRetry(null)
          onAttempt?.()
        } else {
          setGate(null)
          setRetry(null)
          onError(e)
        }
      },
    )
  }, [onAttempt])

  const reset = useCallback(() => { setGate(null); setRetry(null) }, [])

  let prompt: ReactNode = null
  if (gate === 'locked' && retry) prompt = <UnlockPrompt onUnlocked={retry} onFailed={onAttempt} />
  if (gate === 'locked_out') {
    prompt = <p className="terminal-error" role="alert">{errorCopy(new UnlockError('locked_out', ''))}</p>
  }
  return { run, prompt, reset, gated: gate !== null }
}
