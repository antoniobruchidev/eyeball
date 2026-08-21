import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Config } from '../types'

const groups = [
  {
    scope: 'repo',
    docs: [
      { id: 'aaa', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
      { id: 'bbb', kind: 'memory', title: 'one-fact', description: 'a fact', mtime: 1 },
    ],
  },
  { scope: 'api', docs: [
    { id: 'ccc', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
  ] },
]

vi.mock('../lib/api', () => ({ fetchDocs: vi.fn() }))
import { fetchDocs } from '../lib/api'
import { DocsStrip } from './DocsStrip'

const CONFIG: Config = { base_url: 'http://x', port: 7317, preview_port: 7318, terminal: false }

describe('DocsStrip', () => {
  it('renders one chip group per scope', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    expect(screen.getByText('repo')).toBeTruthy()
    expect(screen.getByText('api')).toBeTruthy()
    expect(screen.getByText('one-fact').title).toBe('a fact')
  })

  it('renders nothing when there are no docs', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: [] } as never)
    const { container } = render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(vi.mocked(fetchDocs)).toHaveBeenCalled())
    expect(container.firstChild).toBeNull()
  })

  it('clicking a chip opens a sandboxed iframe to the preview origin', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    fireEvent.click(screen.getByText('one-fact'))
    const frame = document.querySelector('iframe') as HTMLIFrameElement
    expect(frame.src).toContain(':7318/doc/bbb')
    expect(frame.getAttribute('sandbox')).not.toBeNull()
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('refetches the listing on modal open, in addition to the mount fetch', async () => {
    vi.mocked(fetchDocs).mockClear()
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    expect(fetchDocs).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByText('one-fact'))
    await waitFor(() => expect(fetchDocs).toHaveBeenCalledTimes(2))
  })

  it('moves focus into the modal on open and restores it to the chip on close', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    const chip = screen.getByText('one-fact').closest('button') as HTMLButtonElement
    chip.focus()
    fireEvent.click(chip)
    const modal = document.querySelector('.doc-modal') as HTMLElement
    await waitFor(() => expect(modal.contains(document.activeElement)).toBe(true))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.activeElement).toBe(chip)
  })
})
