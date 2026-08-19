import { useEffect, useRef, useState } from 'react'
import { isUsableKey, masked } from '../lib/env'
import type { EnvEntry, EnvFile } from '../types'

interface Props {
  file: EnvFile | null
  error: string | null
  busy: boolean
  onSave: (key: string, value: string) => void
  onDelete: (key: string) => void
  onClose: () => void
}

const RESTART_NOTE =
  'A change here does not reach a running service until it restarts.'

/**
 * The dashboard's first modal, and its first screen that holds secrets.
 *
 * Values are masked by default and revealed a row at a time. The exposure
 * this feature adds is not the API — a cross-origin page cannot read that
 * response, and an agent with a shell could always read the file — it is
 * that the values end up on a screen, in a screenshot, in a scrollback.
 * One click to reveal is a small price for not putting them all there.
 *
 * Presentational: the strip fetches and owns `file`, which is what lets
 * these rows be rendered in a test. A component that fetched on mount
 * would show a spinner and nothing else to `renderToStaticMarkup`, and
 * there is no DOM environment here to drive it further.
 */
export function EnvModal({ file, error, busy, onSave, onDelete, onClose }: Props) {
  const [revealed, setRevealed] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [added, setAdded] = useState<{ key: string; value: string }[]>([])
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // Focus moves into the panel so the keyboard is where the eye is and Esc
  // is heard without hunting for something to click first — and goes back
  // where it came from on close, so a keyboard user is not dumped at the
  // top of the document.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [])

  // A null `file` only ever means "still fetching" — the strip mounts the
  // modal before the request resolves. Rendered without this branch, a null
  // file is indistinguishable from an existing, empty one: same blank path,
  // same empty add-row, same '+' button, offering to "create" a file that
  // may already hold real values.
  const loading = file === null && !error

  const entries: EnvEntry[] = file?.entries ?? []
  // A file with nothing in it still offers one row to type into, so an
  // empty modal is usable rather than a dead end. Once anything has been
  // added, those rows are the ones shown.
  const newRows = added.length
    ? added
    : entries.length === 0
      ? [{ key: '', value: '' }]
      : []

  function startEdit(entry: EnvEntry) {
    setEditing(entry.key)
    setDraft(entry.value)
    setRevealed(entry.key)   // you cannot edit what you cannot see
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label="Edit environment file"
        tabIndex={-1}
        ref={panel}
        onClick={event => event.stopPropagation()}
      >
        <div className="modal-head">
          <h2 className="modal-title">Environment</h2>
          {!loading && <code className="modal-path">{file?.path ?? ''}</code>}
          <button className="link-button" onClick={onClose}>Close</button>
        </div>

        {error && <p className="modal-error">{error}</p>}
        <p className="modal-note">{RESTART_NOTE}</p>

        {loading ? (
          <p className="modal-loading">Loading…</p>
        ) : (
          <>
            <ul className="env-rows">
              {entries.map(entry => (
                <li key={entry.key} className="env-row">
                  <code className="env-key">{entry.key}</code>

                  {!entry.editable ? (
                    <span className="env-locked">{entry.reason}</span>
                  ) : editing === entry.key ? (
                    <>
                      <input
                        className="env-value-input"
                        value={draft}
                        onChange={event => setDraft(event.target.value)}
                        aria-label={`value of ${entry.key}`}
                      />
                      <button
                        className="link-button"
                        disabled={busy}
                        onClick={() => { onSave(entry.key, draft); setEditing(null) }}
                      >
                        Save
                      </button>
                    </>
                  ) : (
                    <>
                      <code className="env-value">
                        {revealed === entry.key ? entry.value : masked(entry.value)}
                      </code>
                      <button
                        className="link-button"
                        onClick={() =>
                          setRevealed(revealed === entry.key ? null : entry.key)}
                      >
                        {revealed === entry.key ? 'Hide' : 'Reveal'}
                      </button>
                      <button className="link-button" onClick={() => startEdit(entry)}>
                        Edit
                      </button>
                      {confirming === entry.key ? (
                        <>
                          <button
                            className="link-button"
                            disabled={busy}
                            onClick={() => { onDelete(entry.key); setConfirming(null) }}
                          >
                            Delete {entry.key}?
                          </button>
                          <button className="link-button" onClick={() => setConfirming(null)}>
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          className="link-button"
                          onClick={() => setConfirming(entry.key)}
                        >
                          Delete
                        </button>
                      )}
                    </>
                  )}
                </li>
              ))}

              {newRows.map((row, index) => (
                <li key={`new-${index}`} className="env-row">
                  <input
                    className="env-key-input"
                    placeholder="KEY"
                    value={row.key}
                    aria-label="new key"
                    onChange={event => setAdded(current => {
                      const next = [...(current.length ? current : newRows)]
                      next[index] = { ...next[index], key: event.target.value }
                      return next
                    })}
                  />
                  <input
                    className="env-value-input"
                    placeholder="value"
                    value={row.value}
                    aria-label="new value"
                    onChange={event => setAdded(current => {
                      const next = [...(current.length ? current : newRows)]
                      next[index] = { ...next[index], value: event.target.value }
                      return next
                    })}
                  />
                  <button
                    className="link-button"
                    disabled={busy || !isUsableKey(row.key)}
                    onClick={() => {
                      onSave(row.key, row.value)
                      setAdded(current => current.filter((_, i) => i !== index))
                    }}
                  >
                    Save
                  </button>
                </li>
              ))}
            </ul>

            <button
              className="link-button"
              onClick={() => setAdded(current => [...current, { key: '', value: '' }])}
            >
              + Add a key
            </button>
          </>
        )}
      </div>
    </div>
  )
}
