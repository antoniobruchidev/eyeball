import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import type { FileContent } from '../types'
import { FileViewer } from './FileViewer'

vi.mock('../lib/api', () => ({
  fetchFile: vi.fn(),
  rawFileUrl: (p: string) => `/raw?path=${p}`,
}))

const file = (over: Partial<FileContent> = {}): FileContent => ({
  path: 'a.py', checkout: '/wt', branch: 'main', commit: 'abc1234def', category: 'python',
  test: false, kind: 'text', size: 12, text: 'x = 1\ny = 2\n', lines: 2, truncated: false, ...over,
})

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('FileViewer', () => {
  it('shows numbered lines, the header and the read-only mark', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(file())
    const { container } = render(<FileViewer path="a.py" checkout="/wt" />)
    expect(await screen.findByText('read-only')).toBeTruthy()
    expect(screen.getByText('main @ abc1234')).toBeTruthy()
    expect(screen.getByText('2 lines · 12 B')).toBeTruthy()
    const numbers = [...container.querySelectorAll('.fv-no')].map(n => n.textContent)
    expect(numbers).toEqual(['1', '2'])
    expect(api.fetchFile).toHaveBeenCalledWith('a.py', '/wt')
  })

  it('says detached for a detached HEAD and leaves out a missing commit', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(file({ branch: null }))
    render(<FileViewer path="a.py" checkout="/wt" />)
    expect(await screen.findByText('detached @ abc1234')).toBeTruthy()
    cleanup()
    vi.mocked(api.fetchFile).mockResolvedValue(file({ branch: null, commit: null }))
    render(<FileViewer path="a.py" checkout="/wt" />)
    expect(await screen.findByText('detached')).toBeTruthy()
  })

  it('renders markdown as a document with a heading', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(
      file({ path: 'SPEC.md', category: 'markdown', text: '# Title\n\nbody\n' }),
    )
    const { container } = render(<FileViewer path="SPEC.md" checkout={null} />)
    await screen.findByText('read-only')
    expect(container.querySelector('h1')?.textContent).toBe('Title')
  })

  it('shows html as literal source, never as markup', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(
      file({ path: 'p.html', category: 'html', text: '<p class="injected">hi</p>\n' }),
    )
    const { container } = render(<FileViewer path="p.html" checkout={null} />)
    await screen.findByText('read-only')
    expect(container.querySelector('p.injected')).toBeNull()
    expect(container.querySelector('.fv-code')?.textContent).toContain('<p class="injected">')
  })

  it('says when the text was cut', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(file({ truncated: true }))
    render(<FileViewer path="a.py" checkout={null} />)
    expect(await screen.findByText('File too large: showing the first 1 MB.')).toBeTruthy()
  })

  it('shows the server reason in place', async () => {
    vi.mocked(api.fetchFile).mockRejectedValue(new Error('not a file git tracks here'))
    render(<FileViewer path="gone.py" checkout={null} />)
    expect(await screen.findByText('not a file git tracks here')).toBeTruthy()
  })

  it('plays media from the raw route', async () => {
    vi.mocked(api.fetchFile).mockResolvedValue(
      file({ path: 'a.mp3', category: 'audio', kind: 'audio', text: null, lines: null }),
    )
    const { container } = render(<FileViewer path="a.mp3" checkout={null} />)
    await screen.findByText('read-only')
    expect(container.querySelector('audio')?.getAttribute('src')).toBe('/raw?path=a.mp3')
  })
})
