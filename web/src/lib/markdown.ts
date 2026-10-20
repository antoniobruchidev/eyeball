import MarkdownIt from 'markdown-it'
import type Token from 'markdown-it/lib/token.mjs'

/** A task's instructions (`what_to_check`), parsed into plain data the
 * dashboard renders as React elements — never as an HTML string. The text
 * is agent-authored and the dashboard origin can hold a terminal, so the
 * output has no way to carry markup: raw HTML stays text, images become
 * their alt text (nothing is fetched), and only http(s) links stay links.
 *
 * Mirrored in mobile/src/markdown.ts; mobile does not import web code. */

export type Inline =
  | { t: 'text'; v: string }
  | { t: 'code'; v: string }
  | { t: 'br' }
  | { t: 'strong' | 'em' | 'span'; c: Inline[] }
  | { t: 'link'; href: string; c: Inline[] }

export type Block =
  | { t: 'p'; c: Inline[] }
  | { t: 'h'; level: number; c: Inline[] }
  | { t: 'ul' | 'ol'; start: number; items: Block[][] }
  | { t: 'quote'; c: Block[] }
  | { t: 'code'; v: string }
  | { t: 'hr' }
  | { t: 'table'; head: Inline[][]; rows: Inline[][][] }

// CommonMark has no tables or strikethrough to worry about. Single newlines
// stay line breaks, so tasks written before markdown read as they did.
const md = new MarkdownIt('commonmark', { html: false, linkify: false, breaks: true })
// Documents (files the owner reads) also get GFM tables.
const docMd = new MarkdownIt('commonmark', { html: false, linkify: false, breaks: true }).enable('table')

const SAFE_LINK = /^https?:\/\//i

function inline(tokens: Token[]): Inline[] {
  const root: Inline[] = []
  const stack: Inline[][] = [root]
  const top = () => stack[stack.length - 1]
  const push = (node: Inline) => {
    const siblings = top()
    const last = siblings[siblings.length - 1]
    if (node.t === 'text' && last?.t === 'text') last.v += node.v
    else siblings.push(node)
  }
  const open = (node: Inline & { c: Inline[] }) => {
    top().push(node)
    stack.push(node.c)
  }
  for (const tok of tokens) {
    switch (tok.type) {
      case 'code_inline': push({ t: 'code', v: tok.content }); break
      case 'softbreak':
      case 'hardbreak': push({ t: 'br' }); break
      case 'strong_open': open({ t: 'strong', c: [] }); break
      case 'em_open': open({ t: 'em', c: [] }); break
      case 'link_open': {
        const href = tok.attrGet('href') ?? ''
        open(SAFE_LINK.test(href) ? { t: 'link', href, c: [] } : { t: 'span', c: [] })
        break
      }
      case 'strong_close':
      case 'em_close':
      case 'link_close':
        if (stack.length > 1) stack.pop()
        break
      default:
        // text, image (its content is the alt text), html_inline (off, but
        // escaped if it ever appears): all of it is shown as text.
        if (tok.content) push({ t: 'text', v: tok.content })
    }
  }
  return root
}

export function parseInstructions(text: string): Block[] {
  return blocksOf(md, text)
}

/** A repo document: the same blocks as the instructions, plus tables. */
export function parseDocument(text: string): Block[] {
  return blocksOf(docMd, text)
}

function blocksOf(parser: MarkdownIt, text: string): Block[] {
  const root: Block[] = []
  // Where blocks go: the root, a list item, or a quote. A list frame holds
  // the list whose items the next list_item_open appends to.
  type Frame = { blocks: Block[] } | { list: Extract<Block, { t: 'ul' | 'ol' }> }
  const stack: Frame[] = [{ blocks: root }]
  const blocks = (): Block[] => {
    const frame = stack[stack.length - 1]
    return 'blocks' in frame ? frame.blocks : root
  }
  let heading = 0
  // Inside a table: the block, the row being filled, and the cell's inline.
  let table: Extract<Block, { t: 'table' }> | null = null
  let row: Inline[][] | null = null
  let inHead = false
  for (const tok of parser.parse(text, {})) {
    switch (tok.type) {
      case 'heading_open': heading = Number(tok.tag.slice(1)) || 1; break
      case 'inline':
        if (row) row.push(inline(tok.children ?? []))
        else if (heading) blocks().push({ t: 'h', level: heading, c: inline(tok.children ?? []) })
        else blocks().push({ t: 'p', c: inline(tok.children ?? []) })
        heading = 0
        break
      case 'table_open':
        table = { t: 'table', head: [], rows: [] }
        blocks().push(table)
        break
      case 'thead_open': inHead = true; break
      case 'thead_close': inHead = false; break
      case 'tr_open': row = []; break
      case 'tr_close':
        if (table && row) {
          if (inHead) table.head = row
          else table.rows.push(row)
        }
        row = null
        break
      case 'table_close': table = null; break
      case 'bullet_list_open':
      case 'ordered_list_open': {
        const list: Extract<Block, { t: 'ul' | 'ol' }> = {
          t: tok.type === 'ordered_list_open' ? 'ol' : 'ul',
          start: Number(tok.attrGet('start') ?? 1),
          items: [],
        }
        blocks().push(list)
        stack.push({ list })
        break
      }
      case 'list_item_open': {
        const frame = stack[stack.length - 1]
        const item: Block[] = []
        if ('list' in frame) frame.list.items.push(item)
        stack.push({ blocks: item })
        break
      }
      case 'blockquote_open': {
        const quote: Block = { t: 'quote', c: [] }
        blocks().push(quote)
        stack.push({ blocks: quote.c })
        break
      }
      case 'list_item_close':
      case 'bullet_list_close':
      case 'ordered_list_close':
      case 'blockquote_close':
        if (stack.length > 1) stack.pop()
        break
      case 'fence':
      case 'code_block':
        blocks().push({ t: 'code', v: tok.content.replace(/\n$/, '') })
        break
      case 'hr': blocks().push({ t: 'hr' }); break
      case 'html_block':
        blocks().push({ t: 'p', c: [{ t: 'text', v: tok.content.replace(/\n$/, '') }] })
        break
    }
  }
  return root
}
