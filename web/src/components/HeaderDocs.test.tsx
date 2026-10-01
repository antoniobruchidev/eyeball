import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Config } from '../types'

// One scope, the ordinary case: a CLAUDE.md, the memory index, and the
// memory files the index links to.
const oneScope = [
  {
    scope: 'repo',
    docs: [
      { id: 'aaa', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
      { id: 'mmm', kind: 'memory_index', title: 'MEMORY.md', description: '', mtime: 1 },
      { id: 'bbb', kind: 'memory', title: 'one-fact', description: 'a fact', mtime: 1 },
    ],
  },
]

// A service whose cwd is a different repo — the cross-repo case that makes
// the scope worth naming.
const twoScopes = [
  ...oneScope,
  { scope: 'api', docs: [
    { id: 'ccc', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
  ] },
]

vi.mock('../lib/api', () => ({ fetchDocs: vi.fn() }))
import { fetchDocs } from '../lib/api'
import { HeaderDocs } from './HeaderDocs'

const CONFIG: Config = { base_url: 'http://x', port: 7317, preview_port: 7318, terminal: false }

describe('HeaderDocs', () => {
  it('offers the contract and the index, never the memories behind it', async () => {
    // The whole point of the change: MEMORY.md is the way in, and the
    // rendered index links to each memory, so listing them here as well
    // put a row of chips in front of navigation that already worked.
    vi.mocked(fetchDocs).mockResolvedValue({ groups: oneScope } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('MEMORY.md')).toBeTruthy())
    expect(screen.getByText('CLAUDE.md')).toBeTruthy()
    expect(screen.queryByText('one-fact')).toBeNull()
  })

  it('leaves the scope off when only one scope has docs', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: oneScope } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('MEMORY.md')).toBeTruthy())
    expect(screen.queryByText('repo')).toBeNull()
  })

  it('names the scope when two repos each bring a contract', async () => {
    // Two buttons both reading `CLAUDE.md` are two different files; without
    // the scope there is nothing on screen to tell them apart.
    vi.mocked(fetchDocs).mockResolvedValue({ groups: twoScopes } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('api')).toBeTruthy())
    // Both of repo's own docs carry it, not just the contract.
    expect(screen.getAllByText('repo')).toHaveLength(2)
    expect(screen.getAllByText('CLAUDE.md')).toHaveLength(2)
  })

  it('renders nothing when there are no docs', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: [] } as never)
    const { container } = render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(vi.mocked(fetchDocs)).toHaveBeenCalled())
    expect(container.firstChild).toBeNull()
  })

  it('renders nothing when a scope carries only memories', async () => {
    // A group is non-empty on the server but contributes no button here,
    // which must read as "no docs" rather than as an empty bar.
    vi.mocked(fetchDocs).mockResolvedValue({
      groups: [{ scope: 'repo', docs: [oneScope[0].docs[2]] }],
    } as never)
    const { container } = render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(vi.mocked(fetchDocs)).toHaveBeenCalled())
    expect(container.firstChild).toBeNull()
  })

  it('clicking a button opens a sandboxed iframe to the preview origin', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: oneScope } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('MEMORY.md')).toBeTruthy())
    fireEvent.click(screen.getByText('MEMORY.md'))
    const frame = document.querySelector('iframe') as HTMLIFrameElement
    expect(frame.src).toContain(':7318/doc/mmm')
    expect(frame.getAttribute('sandbox')).not.toBeNull()
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('refetches the listing on modal open, in addition to the mount fetch', async () => {
    vi.mocked(fetchDocs).mockClear()
    vi.mocked(fetchDocs).mockResolvedValue({ groups: oneScope } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('MEMORY.md')).toBeTruthy())
    expect(fetchDocs).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByText('MEMORY.md'))
    await waitFor(() => expect(fetchDocs).toHaveBeenCalledTimes(2))
  })

  it('moves focus into the modal on open and restores it to the button on close', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: oneScope } as never)
    render(<HeaderDocs config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('MEMORY.md')).toBeTruthy())
    const chip = screen.getByText('MEMORY.md').closest('button') as HTMLButtonElement
    chip.focus()
    fireEvent.click(chip)
    const modal = document.querySelector('.doc-modal') as HTMLElement
    await waitFor(() => expect(modal.contains(document.activeElement)).toBe(true))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.activeElement).toBe(chip)
  })
})
