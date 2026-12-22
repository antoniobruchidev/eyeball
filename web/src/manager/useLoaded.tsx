import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import { useGatedAction } from '../components/useGatedAction'

/** What a dialog shows, fetched once as it opens, behind the terminal lock.
 * `waiting` is what to show while there is no value. */
export function useLoaded<T>(load: () => Promise<T>): { value: T | null; waiting: ReactNode } {
  const [value, setValue] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { run, prompt } = useGatedAction()
  const first = useRef(load)

  useEffect(() => { run(first.current, setValue, e => setError(errorCopy(e))) }, [run])

  const waiting = (
    <>
      {prompt}
      {error && <p className="repo-error" role="alert">{error}</p>}
      {!prompt && !error && <p className="modal-note">Loading…</p>}
    </>
  )
  return { value, waiting }
}
