import { forwardRef, useEffect, useImperativeHandle, useState } from 'react'
import type { RefObject } from 'react'
import type { Task } from '../types'

interface Props {
  task: Task
  onVerdict: (verdict: 'pass' | 'fail', note?: string) => Promise<void>
  onArchive: (reason: string) => Promise<void>
  noteRef: RefObject<HTMLTextAreaElement | null>
}

/** Imperative handle for adopting a screener finding's text into the fail
 * note. The note is React-controlled state (`note` below), so a caller
 * cannot just poke `noteRef.current.value` — React would repaint over it on
 * the next render and silently drop the write. Going through `setNote`
 * keeps the textarea's displayed value and its state in agreement. */
export interface VerdictPanelHandle {
  adoptNote: (text: string) => void
}

export const VerdictPanel = forwardRef<VerdictPanelHandle, Props>(function VerdictPanel(
  { task, onVerdict, onArchive, noteRef },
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

  useImperativeHandle(ref, () => ({
    adoptNote: (text: string) => {
      setNote(text)
      noteRef.current?.focus()
    },
  }), [noteRef])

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

  return (
    <section className="verdict">
      <h2 className="verdict-title">{task.title}</h2>
      <p className="verdict-check">{task.what_to_check}</p>

      {task.note && task.status === 'failed' && (
        <p className="verdict-prior">Previously failed: {task.note}</p>
      )}

      <textarea
        ref={noteRef}
        className="verdict-note"
        value={note}
        onChange={e => setNote(e.target.value)}
        placeholder="What went wrong? The agent reads this as the bug report."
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
        {!archiving && (
          <button className="link-button" disabled={busy}
            onClick={() => setArchiving(true)}>Archive…</button>
        )}
      </div>

      {archiving && (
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
