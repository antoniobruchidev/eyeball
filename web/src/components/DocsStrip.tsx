import { useEffect, useRef, useState } from 'react'
import { fetchDocs } from '../lib/api'
import { docSrc } from '../lib/queue'
import type { Config, DocGroup, DocInfo } from '../types'

// Subtle text marks, not pictographs — matches flash.ts's ✓ / ✕ / ⊘, the
// only other iconography in this UI.
const GLYPHS: Record<DocInfo['kind'], string> = {
  claude_md: '§', memory_index: '≡', memory: '·',
}

/** The agent's contract and notebook, readable beside the queue they
 * produced. Viewer only, and the content renders on the preview origin —
 * never here — so a hostile memory file lands in the same jail a hostile
 * preview does. */
export function DocsStrip({ config }: { config: Config }) {
  const [groups, setGroups] = useState<DocGroup[]>([])
  const [open, setOpen] = useState<DocInfo | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    fetchDocs().then(body => setGroups(body.groups)).catch(() => {})
  }, [])

  // Spec: "The strip fetches /api/docs on mount and on modal open" — a
  // fresh listing on open keeps chip ids honest against a file an agent
  // wrote, renamed, or deleted mid-session, without polling.
  const refresh = () => {
    fetchDocs().then(body => setGroups(body.groups)).catch(() => {})
  }

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  // Mirrors EnvModal's focus handling: move focus into the panel the
  // moment it opens, so a keyboard user lands inside the dialog rather
  // than tabbing out into the page behind it, and give it back to
  // whichever chip opened the modal once it closes.
  useEffect(() => {
    if (!open) return
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [open])

  if (!groups.length) return null
  return (
    <div className="docs-strip">
      {groups.map((group, i) => (
        // Keyed by index + scope, not scope alone: two groups can share a
        // scope when a service's cwd and a step's cwd resolve to different
        // repos (the spec's own cross-repo motivating case), which would
        // otherwise produce duplicate React keys.
        <span className="docs-group" key={`${group.scope}:${i}`}>
          <span className="docs-scope">{group.scope}</span>
          {group.docs.map(doc => (
            <button key={doc.id} className="docs-chip"
                    title={doc.description || undefined}
                    onClick={() => { setOpen(doc); refresh() }}>
              <span aria-hidden="true">{GLYPHS[doc.kind]}</span> {doc.title}
            </button>
          ))}
        </span>
      ))}
      {open && (
        <div className="modal-backdrop" onClick={() => setOpen(null)}>
          <div
            className="modal doc-modal"
            role="dialog"
            aria-modal="true"
            aria-label={open.title}
            tabIndex={-1}
            ref={panel}
            onClick={event => event.stopPropagation()}
          >
            <div className="modal-head">
              <h2 className="modal-title">{open.title}</h2>
              <button className="link-button" onClick={() => setOpen(null)}>Close</button>
            </div>
            <iframe
              className="doc-frame"
              title={open.title}
              src={docSrc(config, window.location.hostname, open.id)}
              /* allow-scripts ONLY — same reasoning as PreviewPane: adding
                 allow-same-origin would hand agent-authored content a real
                 origin back into the dashboard. */
              sandbox="allow-scripts"
            />
          </div>
        </div>
      )}
    </div>
  )
}
