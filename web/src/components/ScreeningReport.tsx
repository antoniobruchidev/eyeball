import { useEffect, useState } from 'react'
import { fetchScreeningShot } from '../lib/api'
import type { Screening, Task } from '../types'

const LABELS: Record<Screening['verdict'], string> = {
  looks_right: 'Claude: looks right',
  looks_wrong: 'Claude: looks wrong',
  could_not_check: 'Claude: could not check',
}

/** The latest screener report for one task. Advisory by design: the badge
 * is a pre-check, never a verification, and the human's Fail flow adopts a
 * finding's text rather than the screener ever writing the note itself. */
export function ScreeningReport({ task, onAdopt }: {
  task: Task
  onAdopt: (text: string) => void
}) {
  const latest = task.screenings[task.screenings.length - 1]
  if (!latest) return null
  return (
    <section className={`screening screening--${latest.verdict}`}>
      <p className="screening-verdict">{LABELS[latest.verdict]}</p>
      <p className="screening-summary">{latest.summary}</p>
      {latest.findings.map((finding, i) => (
        <div className="screening-finding" key={i}>
          <p>{finding.text}</p>
          <button className="button" onClick={() => onAdopt(finding.text)}>
            adopt into fail note
          </button>
          {finding.screenshot && (
            <Shot screeningId={latest.id} name={finding.screenshot} />
          )}
        </div>
      ))}
    </section>
  )
}

/** Evidence images sit behind the dashboard header, which <img src> cannot
 * send — fetched as a blob, shown via an object URL, revoked on unmount. */
function Shot({ screeningId, name }: { screeningId: number; name: string }) {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let revoked: string | null = null
    let gone = false
    fetchScreeningShot(screeningId, name)
      .then(url => {
        if (gone) URL.revokeObjectURL(url)
        else { revoked = url; setSrc(url) }
      })
      .catch(() => {})
    return () => {
      gone = true
      if (revoked) URL.revokeObjectURL(revoked)
    }
  }, [screeningId, name])
  if (!src) return null
  return <img className="screening-shot" src={src} alt={name} />
}
