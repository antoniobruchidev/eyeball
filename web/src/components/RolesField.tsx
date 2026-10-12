import { useEffect, useState } from 'react'
import { parseRoles } from '../lib/roles'

interface Props {
  roles: string[]
  onSave: (roles: string[]) => Promise<boolean>
}

/** The app roles tasks may be filed under, comma-separated. Saved on blur,
 * and only when the parsed list actually changed. */
export function RolesField({ roles, onSave }: Props) {
  const joined = roles.join(', ')
  const [draft, setDraft] = useState(joined)
  const [editing, setEditing] = useState(false)
  // Follows the server while nobody is typing in it.
  useEffect(() => { if (!editing) setDraft(joined) }, [joined, editing])
  return (
    <label className="base-url-field roles-field">
      <span className="base-url-label">roles</span>
      <input
        className="base-url roles-input"
        value={draft}
        placeholder="none (e.g. guest, admin)"
        onFocus={() => setEditing(true)}
        onChange={event => setDraft(event.target.value)}
        onBlur={() => {
          const next = parseRoles(draft)
          if (next.join('\n') === roles.join('\n')) { setEditing(false); return }
          // Stay in editing mode while the save is in flight, so the draft is
          // not snapped back to the old roles; a failed save keeps the typed
          // text for another try, a successful one follows the server.
          void onSave(next).then(ok => { if (ok) setEditing(false) })
        }}
        title="The app roles agents may file checks under, comma-separated."
      />
    </label>
  )
}
