import { useState } from 'react'
import * as api from '../lib/api'
import { relativeTime } from '../lib/devices'
import { useSettled } from '../lib/useSettled'
import type { Device } from '../types'
import { useGatedAction } from './useGatedAction'

interface Props {
  /** Only the pending ones; see `waiting`. */
  devices: Device[]
  /** Passed in so a test can pin the clock. */
  now?: number
  /** After either answer: the list needs refetching. */
  onAnswered: () => void
  /** Take no click on a prompt that has only just come up, or moved up, under
   * the pointer. */
  guardClicks?: boolean
}

function Prompt({ device, now, onAnswered, ready }: {
  device: Device
  now?: number
  onAnswered: () => void
  ready: () => boolean
}) {
  const [name, setName] = useState(device.name)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const { run, prompt, reset, gated } = useGatedAction(onAnswered)

  function answer(call: () => Promise<unknown>) {
    if (!ready()) return
    setBusy(true)
    setError(null)
    run(
      call,
      () => { setBusy(false); onAnswered() },
      (e: unknown) => { setBusy(false); setError(e instanceof Error ? e.message : String(e)) },
    )
  }

  return (
    <div className="device-prompt" role="alertdialog" aria-label="Device waiting">
      <p className="device-prompt-text">
        A new device wants in with the <strong>{device.kind}</strong> token: {device.name},
        {' '}from {device.last_ip}, {relativeTime(device.created_at, now)}.
      </p>
      <div className="device-prompt-row">
        <input
          aria-label="Name"
          value={name}
          onChange={event => setName(event.target.value)}
        />
        <button type="button" disabled={(busy && !gated) || !name.trim()}
          onClick={() => answer(() => api.allowDevice(device.id, name.trim()))}>Allow</button>
        <button type="button" disabled={busy && !gated}
          onClick={() => answer(() => api.denyDevice(device.id))}>Deny</button>
      </div>
      {prompt}
      {gated && (
        <button type="button" onClick={() => { reset(); setBusy(false) }}>Cancel</button>
      )}
      {error && <p className="modal-error">{error}</p>}
    </div>
  )
}

/** One prompt per pending device, pinned top-right until answered. A fixed
 * overlay rather than a window: a stranger knocking should not wait for the
 * owner to open a panel. */
export function DevicePrompts({ devices, now, onAnswered, guardClicks = false }: Props) {
  const settled = useSettled(devices.map(d => d.id).join())
  const ready = () => !guardClicks || settled()
  if (devices.length === 0) return null
  return (
    <div className="device-prompts">
      {devices.map(d => <Prompt key={d.id} device={d} now={now} onAnswered={onAnswered} ready={ready} />)}
    </div>
  )
}
