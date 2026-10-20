import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { parseDocument, parseInstructions } from '../lib/markdown'
import type { Block, Inline } from '../lib/markdown'

/** Agent-written markdown as React elements. See lib/markdown.ts for why
 * no HTML string is ever produced. `document` adds tables, for repo files. */
export function Markdown({ text, className, document }: { text: string; className?: string; document?: boolean }) {
  const blocks = useMemo(() => (document ? parseDocument(text) : parseInstructions(text)), [text, document])
  return <div className={'md' + (className ? ` ${className}` : '')}>{blocks.map((b, i) => block(b, i, document === true))}</div>
}

function block(b: Block, key: number, doc: boolean): ReactNode {
  switch (b.t) {
    case 'p': return <p key={key}>{b.c.map(inline)}</p>
    case 'h': {
      if (!doc) return <p key={key} className="md-h">{b.c.map(inline)}</p>
      const H = (['h1', 'h2', 'h3'] as const)[Math.min(b.level, 3) - 1]
      return <H key={key} className="md-h">{b.c.map(inline)}</H>
    }
    case 'ul': return <ul key={key}>{b.items.map((it, i) => item(it, i, doc))}</ul>
    case 'ol': return <ol key={key} start={b.start}>{b.items.map((it, i) => item(it, i, doc))}</ol>
    case 'quote': return <blockquote key={key}>{b.c.map((c, i) => block(c, i, doc))}</blockquote>
    case 'code': return <pre key={key}><code>{b.v}</code></pre>
    case 'hr': return <hr key={key} />
    case 'table':
      return (
        <table key={key}>
          <thead><tr>{b.head.map((cell, i) => <th key={i}>{cell.map(inline)}</th>)}</tr></thead>
          <tbody>
            {b.rows.map((row, r) => (
              <tr key={r}>{row.map((cell, i) => <td key={i}>{cell.map(inline)}</td>)}</tr>
            ))}
          </tbody>
        </table>
      )
  }
}

function item(blocks: Block[], key: number, doc: boolean): ReactNode {
  return <li key={key}>{blocks.map((b, i) => block(b, i, doc))}</li>
}

function inline(n: Inline, key: number): ReactNode {
  switch (n.t) {
    case 'text': return n.v
    case 'code': return <code key={key}>{n.v}</code>
    case 'br': return <br key={key} />
    case 'strong': return <strong key={key}>{n.c.map(inline)}</strong>
    case 'em': return <em key={key}>{n.c.map(inline)}</em>
    case 'span': return <span key={key}>{n.c.map(inline)}</span>
    case 'link':
      return <a key={key} href={n.href} target="_blank" rel="noopener noreferrer">{n.c.map(inline)}</a>
  }
}
