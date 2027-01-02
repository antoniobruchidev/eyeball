import { useEffect, useState, useSyncExternalStore } from 'react'
import { fetchLongUnlock, hasToken, lock, saveLongUnlock, subscribe } from '../lib/terminalLock'
import { useGatedAction } from './useGatedAction'

/** How long the terminal password holds, for every device and repo of this
 * computer. Nothing where there is no lock to set. */
export function LockTimes() {
  const [long, setLong] = useState<boolean | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { run, prompt } = useGatedAction()

  useEffect(() => {
    let left = false
    fetchLongUnlock().then(value => { if (!left) setLong(value) }, () => {})
    return () => { left = true }
  }, [])

  if (long === null) return null
  const save = (next: boolean) => {
    setError(null)
    setSaving(true)
    run(
      // Off again while the password is typed, which takes as long as it takes.
      () => saveLongUnlock(next).finally(() => setSaving(false)),
      () => setLong(next),
      e => setError(e instanceof Error ? e.message : 'could not save'),
    )
  }
  return (
    <div className="lock-times">
      <label>
        <input type="checkbox" checked={long} disabled={saving} onChange={event => save(event.target.checked)} />
        {' '}Stay unlocked longer
      </label>
      <p className="modal-note">
        {long
          ? 'The terminal password holds for 8 hours without activity, also while the page is hidden. When this device wakes from sleep, the page locks. The phone app locks after 30 minutes in the background.'
          : 'The terminal password holds for 10 minutes without activity. A hidden page locks after 30 seconds, and the phone app as soon as you leave it.'}
        {' '}This is for every device and every repo of this computer.
      </p>
      {!long && (
        <p className="modal-note">
          With it on, lock the screen of your devices when you leave them: whoever gets to one that is open can run commands here. The page can't tell that a screen was locked, only that the device slept.
        </p>
      )}
      {prompt}
      {error && <p className="modal-error" role="alert">{error}</p>}
    </div>
  )
}

/** Locks this page; there only while it is unlocked. */
export function LockNow({ className }: { className?: string }) {
  const unlocked = useSyncExternalStore(subscribe, hasToken)
  return unlocked ? <button type="button" className={className} onClick={lock}>Lock now</button> : null
}
