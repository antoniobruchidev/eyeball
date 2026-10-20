import { useEffect, useMemo, useState } from 'react'
import { fetchFile, rawFileUrl } from '../lib/api'
import { CATEGORY_LABEL, headLabel, languageOf } from '../lib/files'
import { highlightLines } from '../lib/highlight'
import type { FileContent } from '../types'
import { Markdown } from './Markdown'

function sizeLabel(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

/** One repo file, read-only. Text only ever reaches the page as React text
 * nodes, so nothing a file contains can run. */
export function FileViewer({ path, checkout }: { path: string; checkout: string | null }) {
  const [file, setFile] = useState<FileContent | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setFile(null)
    setError(null)
    fetchFile(path, checkout ?? undefined).then(
      f => { if (!cancelled) setFile(f) },
      e => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)) },
    )
    return () => { cancelled = true }
  }, [path, checkout])

  if (error) return <p className="error fv-error">{error}</p>
  if (!file) return <p className="ft-note">loading…</p>

  const raw = rawFileUrl(path, checkout ?? undefined)
  const meta = [
    headLabel(file.branch, file.commit),
    file.lines !== null ? `${file.lines} lines · ${sizeLabel(file.size)}` : sizeLabel(file.size),
    CATEGORY_LABEL[file.category],
  ]
  return (
    <div className="fv">
      <div className="fv-head">
        <span className="fv-path">{path}</span>
        {meta.map((m, i) => <span key={i} className="fv-meta">{m}</span>)}
        <span className="commands-ro">read-only</span>
      </div>
      <div className="fv-body">
        {file.kind === 'text' && <TextBody file={file} path={path} />}
        {file.kind === 'image' && <img className="fv-media" src={raw} alt={path} />}
        {file.kind === 'audio' && <audio className="fv-media" src={raw} controls />}
        {file.kind === 'video' && <video className="fv-media" src={raw} controls />}
        {file.kind === 'binary' && <p className="ft-note">{path.split('/').pop()} · {sizeLabel(file.size)}</p>}
      </div>
    </div>
  )
}

function TextBody({ file, path }: { file: FileContent; path: string }) {
  const text = file.text ?? ''
  const markdown = file.category === 'markdown'
  const lines = useMemo(() => {
    if (markdown) return []
    const all = highlightLines(text, languageOf(path))
    // Text ending in a newline yields one empty line past the last.
    return text.endsWith('\n') ? all.slice(0, -1) : all
  }, [text, path, markdown])
  return (
    <>
      {markdown
        ? <Markdown text={text} document className="fv-doc" />
        : (
          <pre className="fv-code">
            {lines.map((tokens, i) => (
              <div key={i} className="fv-line">
                <span className="fv-no">{i + 1}</span>
                <code>{tokens.length === 0 ? '\n' : tokens.map((t, j) => (
                  t.cls ? <span key={j} className={t.cls}>{t.text}</span> : t.text
                ))}</code>
              </div>
            ))}
          </pre>
        )}
      {file.truncated && <p className="ft-note">File too large: showing the first 1 MB.</p>}
    </>
  )
}
