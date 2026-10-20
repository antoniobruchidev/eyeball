import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import type { FileTree } from '../types'
import { FilesPanel } from './FilesPanel'

vi.mock('../lib/api', () => ({ fetchFileTree: vi.fn() }))

const tree = (over: Partial<FileTree> = {}): FileTree => ({
  branch: 'main', commit: 'abc1234def', manifest: true,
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
    expect(onOpen).toHaveBeenCalledWith('src/eyeball/voice.py')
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
