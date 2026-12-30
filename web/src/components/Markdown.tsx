import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { addressShown, linkShows } from '../lib/links'
import { parseDocument, parseInstructions } from '../lib/markdown'
import type { Block, Inline } from '../lib/markdown'
import { hiddenIn, visible } from '../lib/visible'
import { CopyButton } from './CopyButton'

/** Agent-written markdown as React elements. See lib/markdown.ts for why
 * no HTML string is ever produced. `document` adds tables, for repo files.
 * `copy` is for Claude's replies: it puts the language and a Copy button above
 * each code block, shows where links go, and says what cannot be seen.
 * `writing` says more text is coming, so an unfinished block gets no button. */
export function Markdown({ text, className, document, copy, writing }: {
  text: string; className?: string; document?: boolean; copy?: boolean; writing?: boolean
}) {
  const blocks = useMemo(() => (document ? parseDocument(text) : parseInstructions(text)), [text, document])
  const how: How = { doc: document === true, copy: copy === true, writing: writing === true }
  const hidden = useMemo(() => (copy && !writing ? hiddenOutsideCode(text, blocks) : []), [copy, writing, text, blocks])
  return (
    <div className={'md' + (className ? ` ${className}` : '')}>
      {blocks.map((b, i) => block(b, i, how))}
      <Hidden what="text" codes={hidden} />
    </div>
  )
}

/** Also in what is not drawn, such as a link's title: Copy takes it along. */
function hiddenOutsideCode(text: string, blocks: Block[]): string[] {
  const all = hiddenIn(text)
  for (const code of all.length > 0 ? codesOf(blocks) : []) {
    for (const each of hiddenIn(code)) {
      const place = all.indexOf(each)
      if (place !== -1) all.splice(place, 1)
    }
  }
  return all
}

function codesOf(blocks: Block[]): string[] {
  return blocks.flatMap(b => (
    b.t === 'code' ? [b.exact ?? b.v] : b.t === 'quote' ? codesOf(b.c)
      : b.t === 'ul' || b.t === 'ol' ? b.items.flatMap(codesOf) : []))
}

const NAMED = 8

/** Says what a text hides that is shown as it is. */
function Hidden({ what, codes }: { what: 'text' | 'code'; codes: string[] }) {
  const each = [...new Set(codes)]
  if (each.length === 0) return null
  const more = each.length - NAMED
  return (
    <p className="md-hidden">
      This {what} has characters that you cannot see: {each.slice(0, NAMED).join(', ')}
      {more > 0 && ` and ${more} ${more === 1 ? 'other' : 'others'}`}. Copy takes them along.
    </p>
  )
}

type How = { doc: boolean; copy: boolean; writing: boolean }

function block(b: Block, key: number, how: How): ReactNode {
  switch (b.t) {
    case 'p': return <p key={key}>{b.c.map((n, i) => inline(n, i, how))}</p>
    case 'h': {
      if (!how.doc) return <p key={key} className="md-h">{b.c.map((n, i) => inline(n, i, how))}</p>
      const H = (['h1', 'h2', 'h3'] as const)[Math.min(b.level, 3) - 1]
      return <H key={key} className="md-h">{b.c.map((n, i) => inline(n, i, how))}</H>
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
          {!(how.writing && b.open) && <Hidden what="code" codes={hiddenIn(b.exact ?? b.v, true)} />}
        </div>
      )
    }
    case 'hr': return <hr key={key} />
    case 'table':
      return (
        <table key={key}>
          <thead><tr>{b.head.map((cell, i) => <th key={i}>{cell.map((n, i) => inline(n, i, how))}</th>)}</tr></thead>
          <tbody>
            {b.rows.map((row, r) => (
              <tr key={r}>{row.map((cell, i) => <td key={i}>{cell.map((n, i) => inline(n, i, how))}</td>)}</tr>
            ))}
          </tbody>
        </table>
      )
  }
}

function item(blocks: Block[], key: number, how: How): ReactNode {
  return <li key={key}>{blocks.map((b, i) => block(b, i, how))}</li>
}

function inline(n: Inline, key: number, how: How): ReactNode {
  switch (n.t) {
    case 'text': return n.v
    case 'code': return <code key={key}>{n.v}</code>
    case 'br': return <br key={key} />
    case 'strong': return <strong key={key}>{n.c.map((n, i) => inline(n, i, how))}</strong>
    case 'em': return <em key={key}>{n.c.map((n, i) => inline(n, i, how))}</em>
    case 'span': return <span key={key}>{n.c.map((n, i) => inline(n, i, how))}</span>
    case 'link': return <Link key={key} link={n} how={how} />
  }
}

function Link({ link, how }: { link: Extract<Inline, { t: 'link' }>; how: How }) {
  const words = link.c.map((n, i) => inline(n, i, how))
  const to = (what: ReactNode) => <a href={link.href} target="_blank" rel="noopener noreferrer">{what}</a>
  if (!how.copy) return to(words)
  const text = textOf(link.c)
  const shows = linkShows(text, link.href)
  if (shows === 'text') return to(words)
  // Each on its own for the writing direction: a turn in the text must not reach the address.
  const address = <bdi dir="ltr" className="md-href">{visible(addressShown(link.href), true)}</bdi>
  if (shows === 'address') return <>{to(address)}{text.trim() && <> (written as “<bdi>{visible(text, true)}</bdi>”)</>}</>
  return <>{to(<bdi>{words}</bdi>)} ({address})</>
}

function textOf(nodes: Inline[]): string {
  return nodes.map(n => (n.t === 'br' ? ' ' : 'v' in n ? n.v : textOf(n.c))).join('')
}
