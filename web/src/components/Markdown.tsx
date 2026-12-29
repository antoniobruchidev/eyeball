import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { parseDocument, parseInstructions } from '../lib/markdown'
import type { Block, Inline } from '../lib/markdown'
import { CopyButton } from './CopyButton'

/** Agent-written markdown as React elements. See lib/markdown.ts for why
 * no HTML string is ever produced. `document` adds tables, for repo files.
 * `copy` puts the language and a Copy button above each code block;
 * `writing` says more text is coming, so an unfinished block gets no button. */
export function Markdown({ text, className, document, copy, writing }: {
  text: string; className?: string; document?: boolean; copy?: boolean; writing?: boolean
}) {
  const blocks = useMemo(() => (document ? parseDocument(text) : parseInstructions(text)), [text, document])
  const how: How = { doc: document === true, copy: copy === true, writing: writing === true }
  return <div className={'md' + (className ? ` ${className}` : '')}>{blocks.map((b, i) => block(b, i, how))}</div>
}

type How = { doc: boolean; copy: boolean; writing: boolean }

function block(b: Block, key: number, how: How): ReactNode {
  switch (b.t) {
    case 'p': return <p key={key}>{b.c.map(inline)}</p>
    case 'h': {
      if (!how.doc) return <p key={key} className="md-h">{b.c.map(inline)}</p>
      const H = (['h1', 'h2', 'h3'] as const)[Math.min(b.level, 3) - 1]
      return <H key={key} className="md-h">{b.c.map(inline)}</H>
    }
    case 'ul': return <ul key={key}>{b.items.map((it, i) => item(it, i, how))}</ul>
    case 'ol': return <ol key={key} start={b.start}>{b.items.map((it, i) => item(it, i, how))}</ol>
    case 'quote': return <blockquote key={key}>{b.c.map((c, i) => block(c, i, how))}</blockquote>
    case 'code': {
      const pre = <pre key={key}><code>{b.v}</code></pre>
      if (!how.copy) return pre
      return (
        <div key={key} className="md-code">
          <div className="md-code-head">
            <span className="md-code-lang">{b.lang}</span>
            {!(how.writing && b.open) && <CopyButton text={b.exact ?? b.v} what="code" />}
          </div>
          {pre}
        </div>
      )
    }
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

function item(blocks: Block[], key: number, how: How): ReactNode {
  return <li key={key}>{blocks.map((b, i) => block(b, i, how))}</li>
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
