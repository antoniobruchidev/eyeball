import { HIGHLIGHT_MAX_BYTES, HIGHLIGHT_MAX_LINES, highlightLines, shouldHighlight } from './highlight'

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

describe('shouldHighlight', () => {
  it('highlights ordinary files and skips lockfiles, long files and long texts', () => {
    expect(shouldHighlight('a\nb', 'python')).toBe(true);
    expect(shouldHighlight('a', 'lock')).toBe(false);
    expect(shouldHighlight('x'.repeat(HIGHLIGHT_MAX_BYTES + 1), 'other')).toBe(false);
    expect(shouldHighlight('x\n'.repeat(HIGHLIGHT_MAX_LINES), 'other')).toBe(false);
    expect(shouldHighlight('x\n'.repeat(HIGHLIGHT_MAX_LINES - 1), 'other')).toBe(true);
  });
});
