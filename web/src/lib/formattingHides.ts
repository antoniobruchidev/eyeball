import type Token from 'markdown-it/lib/token.mjs'
import { documentTokens } from './markdown'

/** In what is put together again below: where bold text begins and ends. */
const BOLD = '\u0001'
const BOLD_END = '\u0002'
/** Bold that could also be the signs of a path or a sum: inside a word, or around anything but words. */
const UNCLEAR_BOLD = new RegExp([
  String.raw`[^\s("']${BOLD}`, String.raw`${BOLD}[^\p{L}\p{N}\x60"'(]`,
  String.raw`[^\p{L}\p{N}\x60"').,:;!?]${BOLD_END}`, String.raw`${BOLD_END}(?![)"'.,:;!?]*(?:\s|$))`,
].join('|'), 'u')
/** What may stand before a line's text: quotes, list signs and numbers, a heading's signs. */
const PREFIX = /^(?:[\s>]|(?:[-*+]|\d+[.)]|#{1,6})(?:\s|$))*$/
const RULE = /^[\s>]*(?:[-*_]\s*){3,}$/
/** In the words of a block: spaces that are drawn as one, or not at all beside a line's end. */
const LOST_SPACE = / {2}|\t| \n|\n |^ | $/
const LANGUAGE = /^[\w+#.-]{0,20}$/

/** Whether formatting a document would leave out or change anything a reader
 * could need: an address, a cell without a column, a `*` of a path. Only signs
 * that clearly format may go. In doubt it says yes. `text` is `visible`. */
export function formattingHides(text: string): boolean {
  const lines = text.split('\n')
  const shown = new Set<number>()
  const lists: (number | null)[] = []  // the next number of each open list
  let row: string[] = []
  let line = 0  // of the table's next row

  for (const token of documentTokens(text)) {
    const [start, end] = token.map ?? [0, 0]
    switch (token.type) {
      case 'bullet_list_open': lists.push(null); break
      case 'ordered_list_open': lists.push(Number(token.attrGet('start') ?? 1)); break
      case 'bullet_list_close':
      case 'ordered_list_close': lists.pop(); break
      case 'list_item_open': {
        const number = lists[lists.length - 1]
        if (number === null) break
        if (token.info !== String(number)) return true
        lists[lists.length - 1] = number + 1
        break
      }
      case 'table_open':
        line = start
        break
      case 'tr_open': row = []; break
      case 'tr_close':
        if (!isRow(lines[line], row)) return true
        shown.add(line)
        line += 1
        break
      case 'thead_close':
        // The line of dashes under the head.
        shown.add(line)
        line += 1
        break
      case 'inline': {
        if (!isWhole(token)) return true
        if (!token.map) {
          row.push(token.content)
          break
        }
        const written = token.content.split('\n')
        for (const [i, part] of written.entries()) {
          const source = lines[start + i].trimEnd()
          const words = part.trim()
          if (!source.endsWith(words) || !PREFIX.test(source.slice(0, source.length - words.length))) return true
          shown.add(start + i)
        }
        break
      }
      case 'fence':
        if (!LANGUAGE.test(token.info.trim())) return true
        for (let i = start; i < end; i += 1) shown.add(i)
        break
      case 'code_block':
        for (let i = start; i < end; i += 1) shown.add(i)
        break
      case 'hr':
        if (!RULE.test(lines[start])) return true
        shown.add(start)
    }
  }
  // What is in no block is not drawn, such as the address a link refers to.
  return lines.some((source, i) => !shown.has(i) && !PREFIX.test(source))
}

/** Whether a line of a table holds these cells and no more. */
function isRow(source: string, cells: string[]): boolean {
  const written = source.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim())
  return written.length <= cells.length && cells.every((cell, i) => cell === (written[i] ?? ''))
}

/** Whether a line of text can be put together again from what is drawn of it
 * and clear signs for bold and code. Links, italics and escapes can not, nor
 * spaces that are drawn as one. */
function isWhole({ content, children }: Token): boolean {
  let whole = ''
  let drawn = ''
  for (const token of children ?? []) {
    switch (token.type) {
      case 'text':
        whole += token.content
        drawn += token.content
        break
      case 'softbreak':
      case 'hardbreak':
        whole += '\n'
        drawn += '\n'
        break
      case 'code_inline':
        whole += token.markup + token.content + token.markup
        drawn += token.content
        break
      case 'strong_open':
      case 'strong_close':
        if (token.markup !== '**') return false
        whole += token.type === 'strong_open' ? BOLD : BOLD_END
        break
      default: return false
    }
  }
  if (UNCLEAR_BOLD.test(whole) || LOST_SPACE.test(drawn)) return false
  return whole.replaceAll(BOLD, '**').replaceAll(BOLD_END, '**') === content.replace(/[ \t]*\n[ \t]*/g, '\n')
}
