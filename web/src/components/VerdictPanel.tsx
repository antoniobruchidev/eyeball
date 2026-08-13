import { useEffect, useState } from 'react'
import type { RefObject } from 'react'
import type { Task } from '../types'

interface Props {
  task: Task
  onVerdict: (verdict: 'pass' | 'fail', note?: string) => Promise<void>
  noteRef: RefObject<HTMLTextAreaElement | null>
}

export function VerdictPanel({ task, onVerdict, noteRef }: Props) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setNote('')
    setError(null)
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
      </div>
    </section>
  )
}
