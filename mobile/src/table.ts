import MarkdownIt from 'markdown-it'

export type Align = 'left' | 'center' | 'right'

/** A reply's table segment as cells, for a grid instead of raw pipes. */
export interface Table { header: string[]; align: Align[]; rows: string[][] }

const md = new MarkdownIt('commonmark', { html: false }).enable('table')

/** Parse one markdown table. Cells are plain text: inline formatting is
 * dropped, code spans keep their content. Null when the text is not a table. */
export function parseTable(text: string): Table | null {
  const header: string[] = []
  const align: Align[] = []
  const rows: string[][] = []
  let inHead = false
  let row: string[] | null = null
  for (const tok of md.parse(text, {})) {
    switch (tok.type) {
      case 'thead_open': inHead = true; break
      case 'thead_close': inHead = false; break
      case 'tr_open': row = []; break
      case 'tr_close':
        if (row && !inHead) rows.push(row)
        row = null
        break
      case 'th_open': {
        const style = tok.attrGet('style') ?? ''
        align.push(style.includes('center') ? 'center' : style.includes('right') ? 'right' : 'left')
        break
      }
      case 'inline':
        if (row) {
          const cell = (tok.children ?? []).map((c) => c.content).join('')
          if (inHead) header.push(cell)
          else row.push(cell)
        }
        break
    }
  }
  if (header.length === 0) return null
  return { header, align, rows: rows.map((r) => header.map((_, i) => r[i] ?? '')) }
}
