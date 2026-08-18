import { useEffect, useState } from 'react'
import * as api from '../lib/api'
import { latestVersion } from '../lib/queue'
import type { Task } from '../types'

interface Props {
  src: string
  task: Task
  selectedVersion: number | null
  onSelectVersion: (version: number | null) => void
}

/**
 * A hosted preview document, framed.
 *
 * This is the only iframe left. Dev-server pages are not framed at all
 * any more — that frame rendered blank and could not say why — but a
 * hosted preview is a document this tool served itself, from an origin it
 * controls, so it always renders.
 *
 * `sandbox="allow-scripts"` and nothing else. Adding `allow-same-origin`
 * alongside `allow-scripts` would hand agent-authored JavaScript a real
 * origin back, letting that document reach the dashboard API and mark its
 * own task verified — so that combination is never added, no matter how
 * convenient.
 *
 * Source reads through `api.getPreviewSource`, a dashboard-origin route,
 * rather than `fetch(src)` against the preview origin directly: the
 * preview server sends no Access-Control-Allow-Origin (it exists to be
 * unreachable from anywhere, dashboard included), so a cross-origin fetch
 * against it is silently blocked by the browser even though the iframe's
 * `src` navigation to that same URL works fine. It always asks for
 * `selectedVersion` — the version currently on screen — so Source and the
 * iframe never disagree about which version they're showing.
 */
export function PreviewPane({ src, task, selectedVersion, onSelectVersion }: Props) {
  const [showSource, setShowSource] = useState(false)
  const [source, setSource] = useState<string | null>(null)
  const versions = [...task.previews].sort((a, b) => b.version - a.version)
  const newest = latestVersion(task)

  useEffect(() => {
    setShowSource(false)
    setSource(null)
  }, [src])

  useEffect(() => {
    if (!showSource || source !== null) return
    if (selectedVersion == null) {
      setSource('could not load the document')
      return
    }
    let cancelled = false
    api.getPreviewSource(task.id, selectedVersion)
      .then(t => { if (!cancelled) setSource(t) })
      .catch(() => { if (!cancelled) setSource('could not load the document') })
    return () => { cancelled = true }
  }, [showSource, source, task.id, selectedVersion])

  return (
    <div className="preview-wrap">
      <div className="preview-bar">
        <code className="preview-url">{src}</code>

        {versions.length > 1 && (
          <div className="versions">
            {versions.map(p => (
              <button
                key={p.id}
                className={
                  'version' +
                  (p.version === selectedVersion ? ' version--on' : '') +
                  (p.id === task.verdict_preview_id ? ' version--judged' : '')
                }
                /* Neutral on purpose. The pin outlives the status: after
                   an agent reopens with a new version — the normal fix
                   loop — status is 'pending', so reading the verdict off
                   it would label a version the human passed as one they
                   failed. */
                title={
                  p.id === task.verdict_preview_id
                    ? 'this is the version you reviewed'
                    : undefined
                }
                onClick={() => onSelectVersion(p.version === newest ? null : p.version)}
              >
                v{p.version}{p.version === newest ? ' latest' : ''}
              </button>
            ))}
          </div>
        )}

        <button className="link-button" onClick={() => setShowSource(v => !v)}>
          {showSource ? 'Preview' : 'Source'}
        </button>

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
          sandbox="allow-scripts"
        />
      )}
    </div>
  )
}
