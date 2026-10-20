import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Markdown } from './Markdown'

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
})
