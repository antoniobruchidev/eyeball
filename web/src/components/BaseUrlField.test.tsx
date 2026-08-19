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

  it('carries no aria-label that could drift from the visible text', () => {
    expect(render()).not.toContain('aria-label')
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
