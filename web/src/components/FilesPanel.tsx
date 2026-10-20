import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { fetchFileTree } from '../lib/api'
import { CATEGORY_LABEL, buildTree, filterTree } from '../lib/files'
import type { TreeNode } from '../lib/files'
import type { FileCategory, FileTree } from '../types'
import { FileDot } from './FileDot'

const HINT = 'Add one-line summaries for every file: install the filetree plugin and run /filetree:init.'
const LEGEND: FileCategory[] = ['python', 'ts', 'js', 'css', 'html', 'markdown', 'config', 'image', 'other']

interface Props {
  /** `checkout` is the one the tree listed, so the file opens from there. */
  onOpen: (path: string, checkout: string | null) => void
  /** Narrows the view to a directory Claude sent. */
  prefix?: string
  /** The worktree that directory was sent from; the main checkout when absent. */
  checkout?: string
  onClearPrefix?: () => void
}

/** The repo's tracked files as a tree: a colour dot per type, a one-line
 * summary from FILETREE.md, and a mark where the summary may be out of date. */
export function FilesPanel({ onOpen, prefix, checkout, onClearPrefix }: Props) {
  const [tree, setTree] = useState<FileTree | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [closed, setClosed] = useState<Set<string>>(new Set())

  useEffect(() => {
    let cancelled = false
    setTree(null)
    setError(null)
    fetchFileTree(checkout).then(
      t => { if (!cancelled) setTree(t) },
      e => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)) },
    )
    return () => { cancelled = true }
  }, [checkout])

  const nodes = useMemo(() => {
    if (!tree) return []
    const under = prefix ? prefix.replace(/\/+$/, '') + '/' : ''
    return buildTree(tree.files.filter(f => f.path.startsWith(under)))
  }, [tree, prefix])
  const shown = useMemo(() => filterTree(nodes, query), [nodes, query])

  const toggle = (path: string) =>
    setClosed(c => {
      const next = new Set(c)
      if (!next.delete(path)) next.add(path)
      return next
    })

  function row(n: TreeNode, depth: number): ReactNode {
    const pad = { paddingLeft: 8 + depth * 14 }
    if (n.dir) {
      // A filter shows every match, whatever was collapsed.
      const isOpen = query !== '' || !closed.has(n.path)
      return (
        <li key={n.path}>
          <button className="ft-row ft-dir" style={pad} aria-expanded={isOpen} onClick={() => toggle(n.path)}>
            <span className="ft-caret">{isOpen ? '▾' : '▸'}</span>{n.name}
          </button>
          {isOpen && <ul>{n.children.map(c => row(c, depth + 1))}</ul>}
        </li>
      )
    }
    const f = n.file
    return (
      <li key={n.path}>
        <button className="ft-row" style={pad} onClick={() => onOpen(n.path, tree?.checkout ?? checkout ?? null)} title={n.path}>
          <FileDot category={f.category} test={f.test} />
          <span className="ft-name">{n.name}</span>
          {f.summary && <span className="ft-summary">{f.summary}</span>}
          {f.summary && f.stale && <span className="ft-stale">summary may be stale</span>}
        </button>
      </li>
    )
  }

  return (
    <div className="ft">
      <input
        className="zone-filter"
        type="search"
        placeholder="Filter files"
        aria-label="Filter files"
        value={query}
        onChange={e => setQuery(e.target.value)}
      />
      {prefix && (
        <p className="ft-note">
          Showing {prefix}{' '}
          <button className="link-button" onClick={onClearPrefix}>Show all</button>
        </p>
      )}
      {tree && !tree.manifest && <p className="ft-note">{HINT}</p>}
      {error && <p className="error">{error}</p>}
      {!tree && !error && <p className="ft-note">loading…</p>}
      <ul className="ft-tree">{shown.map(n => row(n, 0))}</ul>
      <div className="ft-legend">
        {LEGEND.map(c => (
          <span key={c}><FileDot category={c} /> {c === 'image' ? 'Image / audio / video' : CATEGORY_LABEL[c]}</span>
        ))}
        <span><FileDot category="other" test /> Test</span>
      </div>
    </div>
  )
}
