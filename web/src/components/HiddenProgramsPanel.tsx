/** "Hidden programs": the programs ticked off in Claude's commands, how many
 * commands each has kept off screen, and Show again. */
import { useCallback, useEffect, useState } from 'react'
import { listMuted, unmute } from '../lib/commands'
import type { MutedProgram } from '../types'

interface Props {
  /** Programs hidden, for the dock badge. */
  onCount: (n: number) => void
  /** Refetched when this moves (a tick in the commands window) and when the
   * window is brought out, so the skipped counts are fresh on opening. */
  tick?: number
  active?: boolean
  /** Called after Show again, so the commands window's ticks follow. */
  onChanged?: () => void
}

export function HiddenProgramsPanel({ onCount, tick = 0, active = true, onChanged }: Props) {
  const [rows, setRows] = useState<MutedProgram[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    const list = await listMuted()
    setRows(list)
    onCount(list.length)
  }, [onCount])

  useEffect(() => {
    if (!active) return
    load().catch(e => setError(e instanceof Error ? e.message : 'could not load hidden programs'))
  }, [active, tick, load])

  const showAgain = (program: string) => {
    unmute(program)
      .then(() => { setError(null); onChanged?.(); return load() })
      .catch(e => setError(e instanceof Error ? e.message : 'could not show that program'))
  }

  return (
    <section className="hidden-programs">
      {error && <p className="terminal-error">{error}</p>}
      {rows && rows.length === 0 && (
        <p className="window-empty">Nothing hidden. Every command Claude runs opens here.</p>
      )}
      {rows?.map(m => (
        <div key={m.program} className="hidden-row">
          <code>{m.program}</code>
          <span className="hidden-meta">
            hidden since {new Date(m.since).toLocaleString()} · {m.skipped} command{m.skipped === 1 ? '' : 's'} not shown
          </span>
          <button className="cmd-btn" onClick={() => showAgain(m.program)}>Show again</button>
        </div>
      ))}
    </section>
  )
}
