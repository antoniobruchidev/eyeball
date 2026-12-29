import { describe, expect, it } from 'vitest'
import { parseDocument, parseInstructions } from './markdown'

describe('parseInstructions', () => {
  it('turns numbered steps with bold and code into a list', () => {
    expect(parseInstructions('1. Open `/cart`\n2. Click **Pay**')).toEqual([
      {
        t: 'ol', start: 1, items: [
          [{ t: 'p', c: [{ t: 'text', v: 'Open ' }, { t: 'code', v: '/cart' }] }],
          [{ t: 'p', c: [{ t: 'text', v: 'Click ' }, { t: 'strong', c: [{ t: 'text', v: 'Pay' }] }] }],
        ],
      },
    ])
  })

  it('keeps a single newline as a line break, so old plain-text tasks read the same', () => {
    expect(parseInstructions('first line\nsecond line')).toEqual([
      { t: 'p', c: [{ t: 'text', v: 'first line' }, { t: 'br' }, { t: 'text', v: 'second line' }] },
    ])
  })

  it('nests lists, quotes and keeps code blocks verbatim', () => {
    const blocks = parseInstructions('- a\n  - b\n\n> note\n\n```\n<b>x</b>\n```\n\n---')
    expect(blocks).toEqual([
      {
        t: 'ul', start: 1, items: [[
          { t: 'p', c: [{ t: 'text', v: 'a' }] },
          { t: 'ul', start: 1, items: [[{ t: 'p', c: [{ t: 'text', v: 'b' }] }]] },
        ]],
      },
      { t: 'quote', c: [{ t: 'p', c: [{ t: 'text', v: 'note' }] }] },
      { t: 'code', v: '<b>x</b>' },
      { t: 'hr' },
    ])
  })

  it('shows raw HTML as text, never as markup', () => {
    expect(parseInstructions('<img src=x onerror=alert(1)> hi')).toEqual([
      { t: 'p', c: [{ t: 'text', v: '<img src=x onerror=alert(1)> hi' }] },
    ])
  })

  it('makes only http(s) links into links', () => {
    expect(parseInstructions('[ok](https://example.com) [bad](javascript:alert(1)) [rel](/cart)')).toEqual([
      {
        t: 'p', c: [
          { t: 'link', href: 'https://example.com', c: [{ t: 'text', v: 'ok' }] },
          { t: 'text', v: ' [bad](javascript:alert(1)) ' },
          { t: 'span', c: [{ t: 'text', v: 'rel' }] },
        ],
      },
    ])
  })

  it('renders an image as its alt text and never loads it', () => {
    expect(parseInstructions('![the logo](https://tracker.example/x.png)')).toEqual([
      { t: 'p', c: [{ t: 'text', v: 'the logo' }] },
    ])
  })

  it('turns a heading into a heading block and keeps emphasis', () => {
    expect(parseInstructions('## Steps\n*then* look')).toEqual([
      { t: 'h', level: 2, c: [{ t: 'text', v: 'Steps' }] },
      { t: 'p', c: [{ t: 'em', c: [{ t: 'text', v: 'then' }] }, { t: 'text', v: ' look' }] },
    ])
  })

  it('returns nothing for empty text', () => {
    expect(parseInstructions('')).toEqual([])
  })

  it('does not know tables: a pipe table stays a paragraph', () => {
    expect(parseInstructions('| a | b |\n|---|---|\n| 1 | 2 |')[0].t).toBe('p')
  })
})

describe('parseDocument', () => {
  it('parses a GFM table into a header row and body rows', () => {
    expect(parseDocument('| a | **b** |\n|---|---|\n| 1 | 2 |')).toEqual([
      {
        t: 'table',
        head: [[{ t: 'text', v: 'a' }], [{ t: 'strong', c: [{ t: 'text', v: 'b' }] }]],
        rows: [[[{ t: 'text', v: '1' }], [{ t: 'text', v: '2' }]]],
      },
    ])
  })

  it('keeps tables inside lists and the blocks around them', () => {
    const blocks = parseDocument('# Title\n\n- | a |\n  |---|\n  | 1 |\n\ntext')
    expect(blocks.map((b) => b.t)).toEqual(['h', 'ul', 'p'])
    const list = blocks[1] as Extract<(typeof blocks)[number], { t: 'ul' | 'ol' }>
    expect(list.items[0][0].t).toBe('table')
  })

  it('keeps raw HTML as literal text', () => {
    expect(parseDocument('<script>x</script>')).toEqual([
      { t: 'p', c: [{ t: 'text', v: '<script>x</script>' }] },
    ])
  })

  it('matches parseInstructions on text without tables', () => {
    const text = '# H\n\n1. one\n2. `two`\n\n> quote\n\n```\ncode\n```\n\n---'
    expect(parseDocument(text)).toEqual(parseInstructions(text))
  })
})

describe('code blocks, for copying', () => {
  type Code = Extract<ReturnType<typeof parseDocument>[number], { t: 'code' }>
  const code = (text: string) => parseDocument(text)[0] as Code
  const copied = (b: Code) => b.exact ?? b.v

  it('keeps tabs, trailing spaces and blank lines', () => {
    expect(copied(code('```\n\n  a  \n\n\tb\t\n\n```'))).toBe('\n  a  \n\n\tb\t\n')
  })

  it('keeps the line ends of the text, while what is shown stays as before', () => {
    const b = code('```\r\na\r\nb\nc\rd\r\n```\r\n')
    expect(b.v).toBe('a\nb\nc\nd')
    expect(b.exact).toBe('a\r\nb\nc\rd')
  })

  it('keeps a NUL character', () => {
    const b = code('```\na\0b\n```')
    expect(b.v).toBe('a\uFFFDb')
    expect(b.exact).toBe('a\0b')
  })

  it('takes off the indentation of a list or quote, and nothing more', () => {
    const list = parseDocument('- item\n\n  ```\r\n  a\r\n    b\r\n  ```')[0] as Extract<
      ReturnType<typeof parseDocument>[number], { t: 'ul' | 'ol' }>
    expect(copied(list.items[0][1] as Code)).toBe('a\r\n  b')
    const quote = parseDocument('> ```\r\n> a\r\n> ```')[0] as { t: 'quote'; c: Code[] }
    expect(copied(quote.c[0])).toBe('a')
  })

  it('reads indented code', () => {
    expect(copied(code('    a\r\n\r\n    \tb\r\n\r\ntext'))).toBe('a\r\n\r\n\tb')
  })

  it('takes the first word of the info string as the language', () => {
    expect(code('```ts title=x\na\n```').lang).toBe('ts')
    expect(code('```\na\n```').lang).toBeUndefined()
  })

  it.each([
    '```', '```\n', '```\na', '```\na\n', '```\na\n\n', '```\na\n``', '````\n```', '```\n    ```',
    '> ```\n> a', '> ```\n>', '- ```\n  a', '- ```\n  a\n\n',
  ])('marks a fence with no end yet as open: %j', (text) => {
    expect(JSON.stringify(parseDocument(text))).toContain('"open":true')
  })

  it.each([
    '```\n```', '```\na\n```', '```\na\n````  \n', '```\n\n```\ntext', '> ```\n> a\n> ```',
    '- ```\n  a\n  ```', '- ```\n  a\n\ntext', '> ```\n> a\n\ntext', '    a',
  ])('does not mark a finished block as open: %j', (text) => {
    expect(JSON.stringify(parseDocument(text))).not.toContain('"open"')
  })
})
