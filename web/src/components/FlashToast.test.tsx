import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { FlashToast } from './FlashToast'

describe('FlashToast', () => {
  it('carries the verdict in a class a stylesheet can colour', () => {
    const markup = renderToStaticMarkup(
      <FlashToast flash={{ id: 1, kind: 'pass', title: 'Cart badge' }} />,
    )
    expect(markup).toContain('flash--pass')
    expect(markup).toContain('Passed · Cart badge')
    expect(markup).toContain('Verified')
  })

  it('is announced to a screen reader rather than seen only', () => {
    const markup = renderToStaticMarkup(
      <FlashToast flash={{ id: 2, kind: 'fail', title: 'Cart badge' }} />,
    )
    expect(markup).toContain('role="status"')
    expect(markup).toContain('aria-live="polite"')
  })

  it('leaves out the zone line for an archive', () => {
    const markup = renderToStaticMarkup(
      <FlashToast flash={{ id: 3, kind: 'archive', title: 'Cart badge' }} />,
    )
    expect(markup).toContain('Archived · Cart badge')
    expect(markup).not.toContain('flash-zone')
  })
})
