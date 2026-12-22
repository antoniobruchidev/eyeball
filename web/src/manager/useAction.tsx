import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import { useGatedAction } from '../components/useGatedAction'

class Cancelled extends Error {}

interface Options<T> {
  /** What is going on, while it is: "stopping…". */
  doing: string
  call: () => Promise<T>
  onDone?: (value: T) => void
  /** True: this error has been dealt with and is not to be shown. */
  onError?: (error: unknown) => boolean
}

/** One action at a time, behind the terminal lock where that applies.
 *
 * From the click until `onChanged` has shown the result, or while the
 * password is awaited, `pending` is true and `act` does nothing: a double
 * click sends once. After a Cancel in the prompt, or once the component has
 * gone, a waiting action does not run any more, whatever becomes of the
 * password. `sending` is true only until the answer is in. A failure has the
 * list fetched again too: it may be why the action failed. */
export function useAction(onChanged: () => Promise<unknown>) {
  const { run, prompt, reset, gated } = useGatedAction()
  const [doing, setDoing] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inFlight = useRef(false)
  const wanted = useRef(0)

  useEffect(() => () => { wanted.current += 1 }, [])

  function act<T>({ doing: what, call, onDone, onError }: Options<T>) {
    if (inFlight.current || gated) return
    const mine = (wanted.current += 1)
    setError(null)
    run(
      async () => {
        if (wanted.current !== mine) throw new Cancelled()
        inFlight.current = true
        setDoing(what)
        setSending(true)
        try {
          const value = await call().finally(() => setSending(false))
          onDone?.(value)
          await onChanged()
        } finally {
          inFlight.current = false
          setDoing(null)
        }
      },
      () => {},
      e => {
        if (e instanceof Cancelled) return
        if (!onError?.(e)) setError(errorCopy(e))
        void onChanged()
      },
    )
  }

  function cancel() {
    wanted.current += 1
    reset()
  }

  const shown: ReactNode = (
    <>
      {prompt && (
        <div className="repo-unlock">
          {prompt}
          <button type="button" className="button" onClick={cancel}>Cancel</button>
        </div>
      )}
      {error && <p className="repo-error" role="alert">{error}</p>}
    </>
  )
  return { act, doing, sending, pending: doing !== null || gated, clearError: () => setError(null), shown }
}

export type Action = ReturnType<typeof useAction>
