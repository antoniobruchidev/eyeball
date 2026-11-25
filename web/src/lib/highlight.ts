import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import typescript from 'highlight.js/lib/languages/typescript'
import javascript from 'highlight.js/lib/languages/javascript'
import css from 'highlight.js/lib/languages/css'
import xml from 'highlight.js/lib/languages/xml'
import json from 'highlight.js/lib/languages/json'
import yaml from 'highlight.js/lib/languages/yaml'
import ini from 'highlight.js/lib/languages/ini'
import bash from 'highlight.js/lib/languages/bash'

for (const [name, language] of Object.entries({
  python, typescript, javascript, css, xml, json, yaml, ini, bash,
})) hljs.registerLanguage(name, language)

/** A run of text with the highlighter's classes (space-joined when spans
 * nest), or null for plain text. */
export type Token = { text: string; cls: string | null }

// A Map, not an object: source text is looked up here too, and a word like
// `constructor` would find Object.prototype's member instead of nothing.
const ENTITIES = new Map([
  ['&amp;', '&'], ['&lt;', '<'], ['&gt;', '>'], ['&quot;', '"'], ['&#x27;', "'"],
])

/** Source text as lines of tokens. The highlighter returns HTML, but only
 * `<span class="hljs-...">`, `</span>` and five entities; a small tag parser
 * turns that back into data, so no HTML string ever reaches the page. A span
 * can cross a newline: each line then repeats the open classes. */
export function highlightLines(text: string, language: string | null): Token[][] {
  const lines: Token[][] = [[]]
  const emit = (chunk: string, cls: string | null) => {
    chunk.split('\n').forEach((part, i) => {
      if (i > 0) lines.push([])
      if (part) lines[lines.length - 1].push({ text: part, cls })
    })
  }
  if (!language || !hljs.getLanguage(language)) {
    emit(text, null)
    return lines
  }
  const html = hljs.highlight(text, { language, ignoreIllegals: true }).value
  const open: string[] = []
  const re = /<span class="([^"]*)">|<\/span>|&(?:amp|lt|gt|quot|#x27);|[^<&]+|[<&]/g
  for (const m of html.matchAll(re)) {
    if (m[1] !== undefined) open.push(m[1])
    else if (m[0] === '</span>') open.pop()
    else emit(ENTITIES.get(m[0]) ?? m[0], open.length ? open.join(' ') : null)
  }
  return lines
}
