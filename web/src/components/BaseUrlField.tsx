interface Props {
  value: string
  onChange: (value: string) => void
  onSave: () => void
}

/**
 * Where the app under test runs.
 *
 * Labelled visibly, not only for screen readers. It used to carry an
 * `aria-label` and nothing else, which left a bare text box sitting in the
 * header — and in a repo whose queue is mostly hosted previews, a reader
 * reasonably concluded it governed the preview pane and that it was wrong.
 * It does not: a hosted preview is served from `preview_port` on its own
 * origin and is built without this value ever being read. This field only
 * ever joins `base_url + task.path` for a task that points at a route on
 * the human's own dev server.
 *
 * The visible text is the accessible name too — no `aria-label`, which
 * would override it and let the two drift apart.
 */
export function BaseUrlField({ value, onChange, onSave }: Props) {
  return (
    <label className="base-url-field">
      <span className="base-url-label">dev server</span>
      <input
        className="base-url"
        value={value}
        onChange={event => onChange(event.target.value)}
        /* Reports the blur and decides nothing. Whether that blur is
           worth a write is settled next to the request itself, so a
           change here cannot bring back the clobber it caused. */
        onBlur={onSave}
        title={
          'Where your app runs. A task’s path is opened against this. ' +
          'Hosted previews are served separately and do not use it.'
        }
      />
    </label>
  )
}
