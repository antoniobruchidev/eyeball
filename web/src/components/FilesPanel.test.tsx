import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import type { FileTree } from '../types'
import { FilesPanel } from './FilesPanel'
import { viewId } from '../lib/windows'

vi.mock('../lib/api', () => ({ fetchFileTree: vi.fn() }))

const tree = (over: Partial<FileTree> = {}): FileTree => ({
  checkout: '/abs/main', branch: 'main', commit: 'abc1234def', manifest: true,
  files: [
    { path: 'src/eyeball/voice.py', size: 10, category: 'python', test: false, summary: 'Speech to text', stale: false },
    { path: 'src/eyeball/api.py', size: 10, category: 'python', test: false, summary: 'HTTP routes', stale: true },
    { path: 'web/app.ts', size: 10, category: 'ts', test: false, summary: null, stale: false },
  ],
  ...over,
})

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('FilesPanel', () => {
  it('lists files with their summary and opens one on click', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    const onOpen = vi.fn()
    render(<FilesPanel onOpen={onOpen} />)
    expect(await screen.findByText('Speech to text')).toBeTruthy()
    fireEvent.click(screen.getByText('voice.py'))
    expect(onOpen).toHaveBeenCalledWith('src/eyeball/voice.py', '/abs/main')
  })

  it('opens a main-checkout file as the same window a check or a send opens', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    const onOpen = vi.fn()
    render(<FilesPanel onOpen={onOpen} />)
    fireEvent.click(await screen.findByText('voice.py'))
    const [path, checkout] = onOpen.mock.calls[0] as [string, string | null]
    // A check's files and a send name the main checkout by its absolute path too.
    expect(viewId(checkout, path)).toBe(viewId('/abs/main', 'src/eyeball/voice.py'))
  })

  it('lists and opens from the checkout a directory was sent from', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree({ checkout: '/abs/wt' }))
    const onOpen = vi.fn()
    render(<FilesPanel onOpen={onOpen} prefix="web/" checkout="/abs/wt" />)
    fireEvent.click(await screen.findByText('app.ts'))
    expect(api.fetchFileTree).toHaveBeenCalledWith('/abs/wt')
    expect(onOpen).toHaveBeenCalledWith('web/app.ts', '/abs/wt')
  })

  it('marks only a stale summary', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    render(<FilesPanel onOpen={() => {}} />)
    await screen.findByText('HTTP routes')
    expect(screen.getAllByText('summary may be stale')).toHaveLength(1)
  })

  it('shows the filetree hint when there is no manifest', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree({ manifest: false }))
    render(<FilesPanel onOpen={() => {}} />)
    expect(await screen.findByText(/run \/filetree:init/)).toBeTruthy()
  })

  it('filters by name or summary, and collapses a directory', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    render(<FilesPanel onOpen={() => {}} />)
    await screen.findByText('voice.py')
    fireEvent.click(screen.getByText('web'))
    expect(screen.queryByText('app.ts')).toBeNull()
    fireEvent.change(screen.getByLabelText('Filter files'), { target: { value: 'routes' } })
    expect(screen.queryByText('voice.py')).toBeNull()
    expect(screen.getByText('api.py')).toBeTruthy()
  })

  it('narrows to a sent directory', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    render(<FilesPanel onOpen={() => {}} prefix="web/" />)
    await waitFor(() => expect(screen.getByText('app.ts')).toBeTruthy())
    expect(screen.queryByText('voice.py')).toBeNull()
  })

  it('clears a sent-directory filter on request', async () => {
    vi.mocked(api.fetchFileTree).mockResolvedValue(tree())
    const onClear = vi.fn()
    render(<FilesPanel onOpen={() => {}} prefix="web/" onClearPrefix={onClear} />)
    await screen.findByText('app.ts')
    fireEvent.click(screen.getByText('Show all'))
    expect(onClear).toHaveBeenCalled()
  })

  it('shows a failed load', async () => {
    vi.mocked(api.fetchFileTree).mockRejectedValue(new Error('owner only'))
    render(<FilesPanel onOpen={() => {}} />)
    expect(await screen.findByText('owner only')).toBeTruthy()
  })
})
