import { useEffect, useRef, useState } from 'react'
import { hasPreview, latestVersion } from '../lib/queue'
import type { Task } from '../types'

const LOAD_HINT_MS = 3500

interface Props {
  src: string
  task: Task
  selectedVersion: number | null
  onSelectVersion: (version: number | null) => void
}

/**
 * The framed app, with an escape hatch that does not depend on detection.
 *
 * Cross-origin load failure is not observable from JavaScript. Browsers
 * fire `load` on an iframe for error documents too, so an X-Frame-Options
 * refusal, a 404 and a dead dev server all look exactly like a successful
 * load from here — which is why a "no onLoad within 3.5s means blocked"
 * swap almost never fires, and never for the two cases the design names.
 * So the "Open ↗" affordance is unconditional: a quiet strip above the
 * frame that always names the URL being shown and always links out. The
 * timer stays only as a supplementary hint for the one case it really
 * does catch — a server that accepts the connection and then never
 * answers — and it never hides the preview.
 *
 * For hosted-preview tasks the iframe carries `sandbox="allow-scripts"`
 * and nothing else. Adding `allow-same-origin` alongside `allow-scripts`
 * would hand agent-authored JavaScript a real origin back, letting that
 * document reach the dashboard API and mark its own task verified — so
 * that combination is never added, no matter how convenient.
 */
export function PreviewPane({ src, task, selectedVersion, onSelectVersion }: Props) {
  const [slow, setSlow] = useState(false)
  const [showSource, setShowSource] = useState(false)
  const [source, setSource] = useState<string | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const hosted = hasPreview(task)
  const versions = [...task.previews].sort((a, b) => b.version - a.version)
  const newest = latestVersion(task)

  useEffect(() => {
    setSlow(false)
    setShowSource(false)
    setSource(null)
    timer.current = window.setTimeout(() => setSlow(true), LOAD_HINT_MS)
    return () => window.clearTimeout(timer.current)
  }, [src])

  useEffect(() => {
    if (!showSource || source !== null) return
    let cancelled = false
    fetch(src)
      .then(r => r.text())
      .then(t => { if (!cancelled) setSource(t) })
      .catch(() => { if (!cancelled) setSource('could not load the document') })
    return () => { cancelled = true }
  }, [showSource, src, source])

  return (
    <div className="preview-wrap">
      <div className="preview-bar">
        <code className="preview-url">{src}</code>

        {hosted && versions.length > 1 && (
          <div className="versions">
            {versions.map(p => (
              <button
                key={p.id}
                className={
                  'version' +
                  (p.version === selectedVersion ? ' version--on' : '') +
                  (p.id === task.verdict_preview_id ? ' version--judged' : '')
                }
                title={
                  p.id === task.verdict_preview_id
                    ? `you ${task.status === 'passed' ? 'passed' : 'failed'} this version`
                    : undefined
                }
                onClick={() => onSelectVersion(p.version === newest ? null : p.version)}
              >
                v{p.version}{p.version === newest ? ' latest' : ''}
              </button>
            ))}
          </div>
        )}

        {hosted && (
          <button className="link-button" onClick={() => setShowSource(v => !v)}>
            {showSource ? 'Preview' : 'Source'}
          </button>
        )}

        <a className="link-button" href={src} target="_blank" rel="noreferrer">
          Open ↗
        </a>
      </div>

      {showSource ? (
        <pre className="preview-source">{source ?? 'loading…'}</pre>
      ) : (
        <iframe
          className="preview"
          src={src}
          title="app preview"
          /* allow-scripts ONLY. Adding allow-same-origin would hand
             agent-authored JavaScript a real origin back. */
          {...(hosted ? { sandbox: 'allow-scripts' } : {})}
          onLoad={() => window.clearTimeout(timer.current)}
        />
      )}

      {slow && !showSource && (
        <p className="preview-hint">
          Still blank? The page may refuse to be framed — use Open ↗.
        </p>
      )}
    </div>
  )
}
