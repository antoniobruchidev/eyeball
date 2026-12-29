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
