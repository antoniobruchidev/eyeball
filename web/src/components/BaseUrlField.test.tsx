import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { BaseUrlField } from './BaseUrlField'

const noop = () => {}

function render(over: Partial<Parameters<typeof BaseUrlField>[0]> = {}) {
  return renderToStaticMarkup(
    <BaseUrlField
      value="http://localhost:5173"
      onChange={noop}
      onSave={noop}
      {...over}
    />,
  )
}

describe('BaseUrlField', () => {
  it('names itself on screen, not only to a screen reader', () => {
    // It used to carry an aria-label and nothing else, so a sighted reader
    // saw a bare box in the header and concluded it was the preview URL.
    expect(render()).toContain('dev server')
  })

  it('wraps the input in a real label, which is now its entire accessible name', () => {
    // The mutation that motivated this test: swapping <label> for <div>
    // left every other assertion green while leaving the input with no
    // accessible name at all — worse than the aria-label it replaced,
    // because the visible text alone gives a screen reader nothing.
    expect(render()).toMatch(/<label\b[\s\S]*<input\b[\s\S]*<\/label>/)
  })

  it('carries no aria-label that could drift from the visible text', () => {
    const markup = render()
    // Paired with a positive assertion: a bare `not.toContain` passes
    // trivially if the component renders nothing at all.
    expect(markup).toContain('<input')
    expect(markup).not.toContain('aria-label')
  })

  it('says what it is for, for anyone who hovers it', () => {
    const markup = render()
    expect(markup).toContain('Where your app runs')
    expect(markup).toContain('Hosted previews are served separately')
  })

  it('shows the configured value', () => {
    expect(render()).toContain('http://localhost:5173')
  })
})
