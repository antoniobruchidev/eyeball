import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { parseInstructions } from '../lib/markdown'
import type { Block, Inline } from '../lib/markdown'

/** Agent-written markdown as React elements. See lib/markdown.ts for why
 * no HTML string is ever produced. */
export function Markdown({ text, className }: { text: string; className?: string }) {
  const blocks = useMemo(() => parseInstructions(text), [text])
  return <div className={'md' + (className ? ` ${className}` : '')}>{blocks.map(block)}</div>
}

function block(b: Block, key: number): ReactNode {
  switch (b.t) {
    case 'p': return <p key={key}>{b.c.map(inline)}</p>
    case 'h': return <p key={key} className="md-h">{b.c.map(inline)}</p>
    case 'ul': return <ul key={key}>{b.items.map(item)}</ul>
    case 'ol': return <ol key={key} start={b.start}>{b.items.map(item)}</ol>
    case 'quote': return <blockquote key={key}>{b.c.map(block)}</blockquote>
    case 'code': return <pre key={key}><code>{b.v}</code></pre>
    case 'hr': return <hr key={key} />
  }
}

function item(blocks: Block[], key: number): ReactNode {
  return <li key={key}>{blocks.map(block)}</li>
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
