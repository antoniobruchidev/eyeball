import { describe, expect, it } from 'vitest'
import { highlightLines } from './highlight'

const joined = (line: { text: string }[]) => line.map((t) => t.text).join('')

describe('highlightLines', () => {
  it('returns tokens whose text is the source, with entities decoded and no markup', () => {
    const [line] = highlightLines('x = "<b>"', 'python')
    expect(joined(line)).toBe('x = "<b>"')
    expect(line.some((t) => t.cls?.includes('string'))).toBe(true)
    expect(line.every((t) => !t.text.includes('<span'))).toBe(true)
  })

  it('gives plain tokens, one line each, without a language', () => {
    expect(highlightLines('a\nb', null)).toEqual([
      [{ text: 'a', cls: null }],
      [{ text: 'b', cls: null }],
    ])
  })

  it('repeats the open class on each line of a span that crosses a newline', () => {
    const lines = highlightLines('/* one\ntwo */ x', 'javascript')
    expect(lines.map(joined)).toEqual(['/* one', 'two */ x'])
    expect(lines[0][0].cls).toContain('comment')
    expect(lines[1][0].cls).toContain('comment')
  })

  it('keeps words that are also Object.prototype members as text', () => {
    // `constructor` arrives as its own chunk inside a span; looked up in a
    // plain object it would come back as a function and crash the viewer.
    const src = 'class A {\n  constructor() { this.toString; x.valueOf; }\n}'
    const lines = highlightLines(src, 'typescript')
    expect(lines.map(joined).join('\n')).toBe(src)
  })

  it('joins nested classes and falls back to plain text for an unknown language', () => {
    const nested = highlightLines('f"{x}"', 'python').flat()
    expect(nested.some((t) => t.cls?.includes(' '))).toBe(true)
    expect(highlightLines('a', 'cobol')).toEqual([[{ text: 'a', cls: null }]])
  })
})
