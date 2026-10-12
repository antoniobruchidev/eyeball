import { forwardRef, useEffect, useImperativeHandle, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { noteLabel } from '../lib/pages'
import type { Task } from '../types'
import { Markdown } from './Markdown'

interface Props {
  task: Task
  onVerdict: (verdict: 'pass' | 'fail', note?: string) => Promise<void>
  onArchive: (reason: string) => Promise<void>
  noteRef: RefObject<HTMLTextAreaElement | null>
  /** Rendered under "what to check": the Open link and file list for a dev-server task. */
  children?: ReactNode
  /** False for the tester token, which may not archive. */
  canArchive?: boolean
  /** True when roles are declared: names the check's role. */
  showRole?: boolean
}

/** Imperative handle for adopting a screener finding's text into the fail
 * note. The note is React-controlled state (`note` below), so a caller
 * cannot just poke `noteRef.current.value` — React would repaint over it on
 * the next render and silently drop the write. Going through `setNote`
 * keeps the textarea's displayed value and its state in agreement. */
export interface VerdictPanelHandle {
  adoptNote: (text: string) => void
  /** Pass with whatever note is drafted — the `p` key's route, so a typed
   * remark is never dropped just because the human used the shortcut. */
  pass: () => void
}

export const VerdictPanel = forwardRef<VerdictPanelHandle, Props>(function VerdictPanel(
  { task, onVerdict, onArchive, noteRef, children, canArchive = true, showRole },
  ref,
) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [archiving, setArchiving] = useState(false)
  const [reason, setReason] = useState('')

  useEffect(() => {
    setNote('')
    setError(null)
    setArchiving(false)
    setReason('')
  }, [task.id])


  async function submit(verdict: 'pass' | 'fail') {
    setError(null)
    if (verdict === 'fail' && !note.trim()) {
      setError('Say what is wrong — the agent reads this as the bug report.')
      noteRef.current?.focus()
      return
    }
    setBusy(true)
    try {
      await onVerdict(verdict, note.trim() || undefined)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not record verdict')
    } finally {
      setBusy(false)
    }
  }

  // No deps: `pass` must see the note as drafted now, not as of mount.
  useImperativeHandle(ref, () => ({
    adoptNote: (text: string) => {
      setNote(text)
      noteRef.current?.focus()
    },
    pass: () => { void submit('pass') },
  }))

  async function submitArchive() {
    if (!reason.trim()) return
    setError(null)
    setBusy(true)
    try {
      await onArchive(reason.trim())
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not archive this task')
    } finally {
      setBusy(false)
    }
  }

  const label = noteLabel(task)

  return (
    <section className="verdict">
      <h2 className="verdict-title">{task.title}</h2>
      {showRole && (
        <p className="verdict-role">{task.role ? `Role: ${task.role}` : 'Any role'}</p>
      )}
      {task.paid === true && <p className="verdict-role">Paid tier</p>}
      {task.kind === 'probe' && (
        <p className="verdict-role">Probe — run it in a desktop browser’s developer console</p>
      )}
      <Markdown className="verdict-check" text={task.what_to_check} />

      {children}

      {label && (
        <p className={`verdict-prior verdict-prior--${task.status}`}>
          {label.label} {label.text}
        </p>
      )}

      {task.verdict_by === 'tester' && (task.status === 'passed' || task.status === 'failed') && (
        <p className="verdict-by">Verdict by a tester</p>
      )}
      {task.verdict_by === 'probe' && (task.status === 'passed' || task.status === 'failed') && (
        <p className="verdict-by">Verdict by the probe token</p>
      )}

      <textarea
        ref={noteRef}
        className="verdict-note"
        value={note}
        onChange={e => setNote(e.target.value)}
        placeholder="Note for the agent (required to fail, optional to pass)."
        rows={2}
      />

      {error && <p className="error">{error}</p>}

      <div className="verdict-actions">
        <button className="button button--pass" disabled={busy}
          onClick={() => submit('pass')}>Pass</button>
        <button className="button button--fail" disabled={busy}
          onClick={() => submit('fail')}>Fail</button>
        {/* Far right, quiet, and two steps: this is the rare action, and it
            must not sit under a hand reaching for Fail. */}
        {canArchive && !archiving && (
          <button className="link-button" disabled={busy}
            onClick={() => setArchiving(true)}>Archive…</button>
        )}
      </div>

      {canArchive && archiving && (
        <div className="archive-row">
          <input
            className="archive-reason"
            value={reason}
            autoFocus
            placeholder="Why does this task no longer apply?"
            aria-label="reason for archiving"
            onChange={e => setReason(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') submitArchive()
              if (e.key === 'Escape') setArchiving(false)
            }}
          />
          <button className="button" disabled={busy || !reason.trim()}
            onClick={submitArchive}>Archive</button>
          <button className="link-button" disabled={busy}
            onClick={() => { setArchiving(false); setReason('') }}>Cancel</button>
        </div>
      )}
    </section>
  )
})
