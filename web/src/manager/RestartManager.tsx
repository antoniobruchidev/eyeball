import { restartManager } from './api'
import { useAction } from './useAction'

/** Where it goes, a restart still waiting for the password goes with it. */
export function RestartManager({ onChanged, onSent }: {
  onChanged: () => Promise<unknown>
  onSent: () => void
}) {
  const { act, doing, pending, shown } = useAction(onChanged)
  return (
    <>
      <button type="button" className="button" disabled={pending}
        onClick={() => act({ doing: 'restarting…', call: restartManager, onDone: onSent })}>
        {doing ?? 'Restart the manager'}
      </button>
      {shown}
    </>
  )
}
