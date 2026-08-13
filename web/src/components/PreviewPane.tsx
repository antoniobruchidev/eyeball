import { useEffect, useRef, useState } from 'react'

const LOAD_TIMEOUT_MS = 3500

/**
 * The framed app, with an escape hatch that does not depend on detection.
 *
 * Cross-origin load failure is not observable from JavaScript. Browsers
 * fire `load` on an iframe for error documents too, so an X-Frame-Options
 * refusal, a 404 and a dead dev server all look exactly like a successful
 * load from here — which is why the old "no onLoad within 3.5s means
 * blocked" swap almost never fired, and never for the two cases the design
 * names. So the "Open ↗" affordance is unconditional: a quiet strip above
 * the frame that always names the URL being shown and always links out.
 * The timer stays only as a supplementary hint for the one case it really
 * does catch — a server that accepts the connection and then never answers
 * — and it never hides the preview.
 */
export function PreviewPane({ baseUrl, path }: { baseUrl: string; path: string }) {
  const src = baseUrl.replace(/\/$/, '') + path
  const [silent, setSilent] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    setSilent(false)
    timer.current = window.setTimeout(() => setSilent(true), LOAD_TIMEOUT_MS)
    return () => window.clearTimeout(timer.current)
  }, [src])

  return (
    <div className="preview-wrap">
      <div className="preview-bar">
        <code className="preview-url">{src}</code>
        {silent && (
          <span className="preview-hint">
            still blank? the page may be refusing to be framed
          </span>
        )}
        <a className="preview-open" href={src} target="_blank" rel="noreferrer">
          Open ↗
        </a>
      </div>
      <iframe
        className="preview"
        src={src}
        title="app preview"
        onLoad={() => {
          window.clearTimeout(timer.current)
          setSilent(false)
        }}
      />
    </div>
  )
}
