import { useEffect, useRef, useState, type ReactNode } from 'react'
import { isUsableKey, masked, stillCurrent, withAddedRow, type NewRow, type RowRef } from '../lib/env'
import type { EnvEntry, EnvFile } from '../types'

interface Props {
  file: EnvFile | null
  error: string | null
  busy: boolean
  onSave: (key: string, value: string) => void
  onDelete: (key: string) => void
  onClose: () => void
  /** The terminal-unlock prompt while the lock refuses a read or a write;
   * the strip owns the gate, the modal only shows it. */
  prompt?: ReactNode
}

const RESTART_NOTE =
  'A change here does not reach a running service until it restarts.'

type PendingSave =
  | { kind: 'edit'; line: number }
  | { kind: 'add'; index: number }
  | null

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
export function EnvModal({ file, error, busy, onSave, onDelete, onClose, prompt = null }: Props) {
  // Rows are identified by line, not key: two entries can legitimately share
  // a key (the server keeps the last one live and marks the rest
  // `editable: false`), and `line` is the one thing that stays unique per
  // row even then.
  //
  // Each is stored as a `RowRef` — line *and* key — rather than a bare line
  // number. `entries` can be replaced out from under this component (a 409
  // triggers a refetch in the strip), and if a concurrent external edit
  // inserted or removed a line above, the line number alone would silently
  // point at a different entry after the refetch. `stillCurrent` below is
  // what drops a reference once that has happened, rather than letting a
  // save, reveal or delete land on the wrong key.
  const [revealedState, setRevealedState] = useState<RowRef>(null)
  const [editingState, setEditingState] = useState<RowRef>(null)
  const [draft, setDraft] = useState('')
  const [confirmingState, setConfirmingState] = useState<RowRef>(null)
  const [added, setAdded] = useState<NewRow[]>([])
  const panel = useRef<HTMLDivElement>(null)

  const entries: EnvEntry[] = file?.entries ?? []
  const revealed = stillCurrent(revealedState, entries)?.line ?? null
  const editing = stillCurrent(editingState, entries)?.line ?? null
  const confirming = stillCurrent(confirmingState, entries)?.line ?? null

  // A write in flight is tracked by which row asked for it, not by its
  // content — `busy` and `error` are the only signal the strip gives back,
  // so this is what lets the effect below tell "my save settled" from
  // "some other save settled" and decide whether to drop the draft.
  const [pendingSave, setPendingSave] = useState<PendingSave>(null)
  const wasBusy = useRef(busy)

  // A failed write must not discard what was typed: `editing`/`added` are
  // only cleared here, once `busy` has gone from true back to false with no
  // `error` — i.e. once the write is known to have succeeded. On a busy ->
  // idle transition that carries an error, the row is left exactly as the
  // human left it so they can retry or correct it.
  useEffect(() => {
    const was = wasBusy.current
    wasBusy.current = busy
    if (!was || busy || !pendingSave) return
    if (!error) {
      if (pendingSave.kind === 'edit') {
        setEditingState(current => (current?.line === pendingSave.line ? null : current))
      } else {
        setAdded(current => current.filter((_, i) => i !== pendingSave.index))
      }
    }
    setPendingSave(null)
  }, [busy, error, pendingSave])

  useEffect(() => {
    function focusable(): HTMLElement[] {
      const root = panel.current
      if (!root) return []
      return Array.from(
        root.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), ' +
            'select:not([disabled]), textarea:not([disabled]), ' +
            '[tabindex]:not([tabindex="-1"])',
        ),
      )
    }

    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        // Esc abandons whatever row is in progress rather than the whole
        // modal — an edit draft or an add-row draft — and only closes the
        // modal once there is nothing left to abandon.
        if (editing !== null) { setEditingState(null); return }
        if (added.length > 0) { setAdded([]); return }
        onClose()
        return
      }

      if (event.key !== 'Tab') return

      // Trap focus inside the panel: Tab/Shift+Tab past either end wraps
      // to the other end instead of walking out into the page behind a
      // panel that may be showing secrets.
      const items = focusable()
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      const current = document.activeElement as HTMLElement | null
      const inside = current !== null && items.includes(current)

      if (event.shiftKey) {
        if (!inside || current === first) {
          event.preventDefault()
          last.focus()
        }
      } else {
        if (!inside || current === last) {
          event.preventDefault()
          first.focus()
        }
      }
    }

    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, editing, added])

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
  const loading = file === null && !error && !prompt
  // Refused before the file was read: there is nothing to list yet, only
  // the password prompt.
  const awaitingUnlock = file === null && !error && !!prompt

  // A file with nothing in it still offers one row to type into, so an
  // empty modal is usable rather than a dead end. Once anything has been
  // added, those rows are the ones shown.
  const newRows = added.length
    ? added
    : entries.length === 0
      ? [{ key: '', value: '' }]
      : []

  function startEdit(entry: EnvEntry) {
    const ref = { line: entry.line, key: entry.key }
    setEditingState(ref)
    setDraft(entry.value)
    setRevealedState(ref)   // you cannot edit what you cannot see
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
          {!loading && !awaitingUnlock && <code className="modal-path">{file?.path ?? ''}</code>}
          <button className="link-button" onClick={onClose}>Close</button>
        </div>

        {error && <p className="modal-error">{error}</p>}
        {prompt}
        <p className="modal-note">{RESTART_NOTE}</p>

        {awaitingUnlock ? null : loading ? (
          <p className="modal-loading">Loading…</p>
        ) : (
          <>
            <ul className="env-rows">
              {entries.map(entry => (
                <li key={entry.line} className="env-row">
                  <code className="env-key">{entry.key}</code>

                  {!entry.editable ? (
                    <span className="env-locked">{entry.reason}</span>
                  ) : editing === entry.line ? (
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
                        onClick={() => {
                          onSave(entry.key, draft)
                          setPendingSave({ kind: 'edit', line: entry.line })
                        }}
                      >
                        Save
                      </button>
                    </>
                  ) : (
                    <>
                      <code className="env-value">
                        {revealed === entry.line ? entry.value : masked(entry.value)}
                      </code>
                      <button
                        className="link-button"
                        onClick={() =>
                          setRevealedState(revealed === entry.line
                            ? null
                            : { line: entry.line, key: entry.key })}
                      >
                        {revealed === entry.line ? 'Hide' : 'Reveal'}
                      </button>
                      <button className="link-button" onClick={() => startEdit(entry)}>
                        Edit
                      </button>
                      {confirming === entry.line ? (
                        <>
                          <button
                            className="link-button"
                            disabled={busy}
                            onClick={() => { onDelete(entry.key); setConfirmingState(null) }}
                          >
                            Delete {entry.key}?
                          </button>
                          <button className="link-button" onClick={() => setConfirmingState(null)}>
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          className="link-button"
                          onClick={() =>
                            setConfirmingState({ line: entry.line, key: entry.key })}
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
                      setPendingSave({ kind: 'add', index })
                    }}
                  >
                    Save
                  </button>
                </li>
              ))}
            </ul>

            <button
              className="link-button"
              onClick={() => setAdded(current => withAddedRow(current, newRows))}
            >
              + Add a key
            </button>
          </>
        )}
      </div>
    </div>
  )
}
