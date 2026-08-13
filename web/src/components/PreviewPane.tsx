import { useEffect, useRef, useState } from 'react'

const LOAD_TIMEOUT_MS = 3500

export function PreviewPane({ baseUrl, path }: { baseUrl: string; path: string }) {
  const src = baseUrl.replace(/\/$/, '') + path
  const [blocked, setBlocked] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    setBlocked(false)
    timer.current = window.setTimeout(() => setBlocked(true), LOAD_TIMEOUT_MS)
    return () => window.clearTimeout(timer.current)
  }, [src])

  if (blocked) {
    return (
      <div className="preview preview--blocked">
        <p>This page did not load in the embedded frame.</p>
        <p className="muted">
          It may refuse framing, or your dev server may not be running at{' '}
          <code>{baseUrl}</code>.
        </p>
        <a className="button" href={src} target="_blank" rel="noreferrer">
          Open <code>{path}</code> in a new tab ↗
        </a>
      </div>
    )
  }

  return (
    <iframe
      className="preview"
      src={src}
      title="app preview"
      onLoad={() => window.clearTimeout(timer.current)}
    />
  )
}
