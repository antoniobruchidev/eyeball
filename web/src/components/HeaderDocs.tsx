import { useEffect, useRef, useState } from 'react'
import { fetchDocs } from '../lib/api'
import { docSrc } from '../lib/queue'
import type { Config, DocGroup, DocInfo } from '../types'

// Subtle text marks, not pictographs — matches flash.ts's ✓ / ✕ / ⊘, the
// only other iconography in this UI.
const GLYPHS: Record<string, string> = { claude_md: '§', memory_index: '≡' }

interface Entry {
  scope: string
  doc: DocInfo
}

/** The two docs worth a permanent button: the contract and the index.
 *
 * The individual memory files are deliberately left out. The server still
 * lists them — it must, because that listing is what resolves MEMORY.md's
 * links to its own entries — but the rendered index already navigates to
 * every one of them, so repeating them here was a row of chips in front of
 * a door that was already open. */
function contractDocs(groups: DocGroup[]): Entry[] {
  const entries: Entry[] = []
  for (const group of groups) {
    for (const doc of group.docs) {
      if (doc.kind === 'claude_md' || doc.kind === 'memory_index') {
        entries.push({ scope: group.scope, doc })
      }
    }
  }
  return entries
}

/** The agent's contract and notebook, one click from the header. Viewer
 * only, and the content renders on the preview origin — never here — so a
 * hostile memory file lands in the same jail a hostile preview does. */
export function HeaderDocs({ config }: { config: Config }) {
  const [groups, setGroups] = useState<DocGroup[]>([])
  const [open, setOpen] = useState<DocInfo | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    fetchDocs().then(body => setGroups(body.groups)).catch(() => {})
  }, [])

  // Spec: "The strip fetches /api/docs on mount and on modal open" — a
  // fresh listing on open keeps ids honest against a file an agent wrote,
  // renamed, or deleted mid-session, without polling.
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
  // whichever button opened the modal once it closes.
  useEffect(() => {
    if (!open) return
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [open])

  const entries = contractDocs(groups)
  // Named only when it distinguishes something. One repo is the ordinary
  // case and its scope reads as noise beside the filename; two repos each
  // bringing a `CLAUDE.md` is the case where the button alone is ambiguous.
  const showScope = new Set(entries.map(e => e.scope)).size > 1

  // Not "no groups": a scope that carries nothing but memory files is a
  // non-empty group with no button in it, and an empty bar in the header
  // would be worse than none.
  if (!entries.length) return null
  return (
    <div className="header-docs">
      {entries.map(({ scope, doc }) => (
        // Keyed on the doc id — the hash of its absolute path, so two
        // scopes pointing at one file cannot collide the way `scope:title`
        // would.
        <button key={doc.id} className="docs-chip"
                title={doc.description || undefined}
                onClick={() => { setOpen(doc); refresh() }}>
          {showScope && <span className="docs-scope">{scope}</span>}
          <span aria-hidden="true">{GLYPHS[doc.kind]}</span> {doc.title}
        </button>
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
              src={docSrc(config, window.location.hostname, open.id, window.location.protocol)}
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
