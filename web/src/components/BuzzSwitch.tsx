import { useState } from 'react'
import * as api from '../lib/api'

interface Props {
  /** The server's `buzz`; absent from older servers, which always buzz. */
  buzz: boolean | undefined
  onSaved: (buzz: boolean) => void
  onError: (message: string) => void
}

/** Owner-only: turns this repo's phone notifications off while you are at the
 * desk. What they were about still waits in the app. Shows the server's saved
 * value, not the click. */
export function BuzzSwitch({ buzz, onSaved, onError }: Props) {
  const [saving, setSaving] = useState(false)
  const on = buzz !== false
  return (
    <label
      className="buzz-switch"
      title="Off while you're at the desk: no phone notifications. Replies and questions still wait in the app"
    >
      <input
        type="checkbox"
        checked={on}
        disabled={saving}
        onChange={() => {
          setSaving(true)
          api.putConfig({ buzz: !on })
            .then(saved => onSaved(saved.buzz !== false))
            .catch(e => onError(e instanceof Error ? e.message : 'failed to save buzz'))
            .finally(() => setSaving(false))
        }}
      />
      <span>Buzz my phone</span>
    </label>
  )
}
