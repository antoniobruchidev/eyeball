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

  it('joins nested classes and falls back to plain text for an unknown language', () => {
    const nested = highlightLines('f"{x}"', 'python').flat()
    expect(nested.some((t) => t.cls?.includes(' '))).toBe(true)
    expect(highlightLines('a', 'cobol')).toEqual([[{ text: 'a', cls: null }]])
  })
})
