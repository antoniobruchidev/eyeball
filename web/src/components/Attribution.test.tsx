import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { Attribution } from './Attribution'

afterEach(cleanup)

describe('Attribution', () => {
  it('links the licence-required credit to the author site in a new tab', () => {
    render(<Attribution />)
    const link = screen.getByRole('link', { name: 'Built on Eyeball by Antonio Bruchi' })
    expect(link.getAttribute('href')).toBe('https://antoniobruchi.dev')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toContain('noopener')
  })
})
