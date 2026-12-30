import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { copyOnClick } from '../lib/clipboard'
import { Markdown } from './Markdown'

vi.mock('../lib/clipboard', () => ({ copyOnClick: vi.fn().mockResolvedValue(false) }))

describe('Markdown', () => {
  it('renders steps as a styled list with bold and code', () => {
    const { container } = render(<Markdown text={'1. Open `/cart`\n2. Click **Pay**'} />)
    expect(container.querySelectorAll('ol > li')).toHaveLength(2)
    expect(container.querySelector('code')?.textContent).toBe('/cart')
    expect(container.querySelector('strong')?.textContent).toBe('Pay')
  })

  it('opens http(s) links in a new tab, without an opener', () => {
    const { container } = render(<Markdown text="[docs](https://example.com)" />)
    const a = container.querySelector('a')!
    expect(a.getAttribute('href')).toBe('https://example.com')
    expect(a.getAttribute('target')).toBe('_blank')
    expect(a.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it('renders a table as a plain HTML table when asked for a document', () => {
    const text = '| a | b |\n|---|---|\n| 1 | <i>2</i> |'
    const { container } = render(<Markdown text={text} document />)
    expect(Array.from(container.querySelectorAll('th')).map((c) => c.textContent)).toEqual(['a', 'b'])
    expect(Array.from(container.querySelectorAll('tbody td')).map((c) => c.textContent)).toEqual(['1', '<i>2</i>'])
    expect(container.querySelector('i')).toBeNull()
  })

  it('puts no element from the text into the page', () => {
    const { container } = render(
      <Markdown text={'<img src=x onerror="window.pwned=1"> ![a](https://x/y.png) [b](javascript:void(0))'} />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('a')).toBeNull()
    expect(container.textContent).toContain('<img src=x')
  })

  it('copies exactly what stands in the fence', async () => {
    render(<Markdown text={'```\n  a\n\n\tb\n```'} document copy />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy code' })) })
    expect(copyOnClick).toHaveBeenLastCalledWith('  a\n\n\tb')
  })

  it('copies the line ends of the text', async () => {
    render(<Markdown text={'```\r\na\r\nb\r\n```'} document copy />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy code' })) })
    expect(copyOnClick).toHaveBeenLastCalledWith('a\r\nb')
  })

  it('puts the language and Copy above the block, outside what scrolls', () => {
    const { container } = render(<Markdown text={'```ts title=x\na\n```'} document copy />)
    expect(container.querySelector('.md-code-head')?.textContent).toBe('tsCopy')
    expect(container.querySelector('pre button')).toBeNull()
    expect(container.querySelector('.md-code > pre > code')?.textContent).toBe('a')
  })

  it('shows a language as text, never as markup', () => {
    const { container } = render(<Markdown text={'```<img/src=x>\na\n```'} document copy />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('.md-code-lang')?.textContent).toBe('<img/src=x>')
  })

  it('adds nothing to code blocks without copy', () => {
    const { container } = render(<Markdown text={'```ts\na\n```'} document />)
    expect(container.querySelector('.md')?.innerHTML).toBe('<pre><code>a</code></pre>')
  })

  it('has Copy on indented code and on code in lists and quotes', () => {
    render(<Markdown text={'    a\n\n- ```\n  b\n  ```\n\n> ```\n> c\n> ```'} document copy />)
    expect(screen.getAllByRole('button', { name: 'Copy code' })).toHaveLength(3)
  })

  it('while the text is being written, holds Copy back from the unfinished block only', () => {
    const text = '```\ndone\n```\n\n```sh\nhalf'
    const { rerender } = render(<Markdown text={text} document copy writing />)
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(screen.getByText('sh')).toBeTruthy()
    rerender(<Markdown text={text} document copy writing={false} />)
    expect(screen.getAllByRole('button')).toHaveLength(2)
  })
})

describe('what a reply hides', () => {
  const show = (text: string, copy = true) => render(<Markdown text={text} document copy={copy} />).container
  const notes = (container: Element) => [...container.querySelectorAll('.md-hidden')].map(each => each.textContent)

  it('is said under the block of code that has it, and Copy gives the exact text', async () => {
    const container = show('Run:\n\n```sh\nrm a\u202e\u200b\u200b\n```\n\n```\nls\n```')
    expect(notes(container)).toEqual(['This code has characters that you cannot see: \\u202e, \\u200b. Copy takes them along.'])
    expect(container.querySelector('.md-code')!.contains(container.querySelector('.md-hidden'))).toBe(true)
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Copy code' })[0]) })
    expect(copyOnClick).toHaveBeenLastCalledWith('rm a\u202e\u200b\u200b')
  })

  it('is said under the reply when its text has it, also in what is not drawn', () => {
    const said = ['This text has characters that you cannot see: \\u200b. Copy takes them along.']
    expect(notes(show('pay\u200bpal'))).toEqual(said)
    expect(notes(show('- a\n  > `x\u200b`'))).toEqual(said)
    expect(notes(show('[a](https://example.com "\u200b")'))).toEqual(said)
    expect(notes(show('pay\u200bpal\n\n- list\n\n      in\u200bcode'))).toHaveLength(2)
  })

  it('is no more than a list of the first few', () => {
    const all = Array.from({ length: 30 }, (_, i) => String.fromCodePoint(0xe0041 + i)).join('')
    expect(notes(show(`a${all}`))[0]).toMatch(/^This text has characters that you cannot see: (\\U000e00\w\w, ){7}\\U000e00\w\w and 22 others\./)
  })

  it('is said only for replies', () => {
    expect(notes(show('pay\u200bpal\n\n```\na\u202e\n```', false))).toEqual([])
    expect(notes(show('All plain.\n\n```\nls\r\n```'))).toEqual([])
  })
})

describe('a link in a reply', () => {
  const show = (text: string) => render(<Markdown text={text} document copy />).container.querySelector('p')!

  it('shows its address after other words, and once if it is written out', () => {
    expect(show('See [the docs](https://example.com/a).').textContent).toBe('See the docs (https://example.com/a).')
    expect(show('[**bold** `code`](https://example.com)').textContent).toBe('bold code (https://example.com)')
    for (const same of ['<https://example.com/a>', '[https://example.com](https://example.com/)', '[example.com/a](https://example.com/a)',
      '[https://example.com/città](https://example.com/citt%C3%A0)']) {
      expect(show(same).textContent).not.toContain('(')
    }
  })

  it('is named by the host it leads to when a name before it looks like one', () => {
    for (const [source, shown] of [
      ['<https://google.com@evil.example>', 'https://evil.example/ (written as “https://google.com@evil.example”)'],
      ['[https://a:b@evil.example/x](https://a:b@evil.example/x)', 'https://evil.example/x (written as “https://a:b@evil.example/x”)'],
      ['[docs](https://google.com@evil.example/x)', 'docs (https://evil.example/x)'],
      ['<https://example.com/@name>', 'https://example.com/@name'],
    ]) {
      expect(show(source).textContent).toBe(shown)
    }
  })

  it('is named by its address when its text looks like another one', () => {
    const p = show('Go to [https://bank.example](https://evil.example/x).')
    expect(p.querySelector('a')!.textContent).toBe('https://evil.example/x')
    expect(p.textContent).toBe('Go to https://evil.example/x (written as “https://bank.example”).')
    for (const text of ['www.bank.example', 'bank.example', 'log in at bank.example/login', '`https://bank.example`',
      'http\u200bs://bank.example', 'https://bаnk.example', 'https://evil.example/x?to=1', 'bank\u2024example', 'https:⁄⁄bank']) {
      expect(show(`[${text}](https://evil.example/x)`).querySelector('a')!.textContent).toBe('https://evil.example/x')
    }
  })

  it('shows letters of other scripts in a host as they are looked up', () => {
    const p = show('<https://bаnk.example>')  // the second letter is Cyrillic
    expect(p.querySelector('a')!.textContent).toContain('https://xn--')
  })

  it('writes out what hides in its text', () => {
    expect(show('[bank.example\u202e](https://evil.example)').textContent).toContain('“bank.example\\u202e”')
  })

  it('stays as it is outside a reply', () => {
    const { container } = render(<Markdown text="[docs](https://example.com)" document />)
    expect(container.textContent).toBe('docs')
  })
})
