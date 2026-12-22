import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { AllReposLink } from './AllReposLink'

afterEach(cleanup)

const href = () => screen.getByRole('link', { name: 'All repos' }).getAttribute('href')

describe('AllReposLink', () => {
  it('opens the manager on the host name and scheme of the page, in the same tab', () => {
    render(<AllReposLink port={7307} page={new URL('https://my-box.example.ts.net:7317/x?y=1')} />)
    expect(href()).toBe('https://my-box.example.ts.net:7307/')
    expect(screen.getByRole('link').getAttribute('target')).toBeNull()
  })

  it.each([
    ['http://127.0.0.1:7317/', 'http://127.0.0.1:7307/'],
    ['http://[::1]:7317/', 'http://[::1]:7307/'],
  ])('keeps an address usable: %s', (page, expected) => {
    render(<AllReposLink port={7307} page={new URL(page)} />)
    expect(href()).toBe(expected)
  })

  it.each([
    ['http://my-box:7317/', 'https', 'https://my-box:7307/'],
    ['https://my-box:7317/', 'http', 'http://my-box:7307/'],
    ['https://my-box:7317/', null, 'https://my-box:7307/'],
  ] as const)('from %s, a manager on %s', (page, scheme, expected) => {
    render(<AllReposLink port={7307} scheme={scheme} page={new URL(page)} />)
    expect(href()).toBe(expected)
  })

  it('follows the page it is on by default', () => {
    render(<AllReposLink port={7307} />)
    expect(href()).toBe(`${window.location.protocol}//${window.location.hostname}:7307/`)
  })

  it.each([null, undefined])('renders nothing when the port is %s', port => {
    const { container } = render(<AllReposLink port={port} />)
    expect(container.innerHTML).toBe('')
  })
})
