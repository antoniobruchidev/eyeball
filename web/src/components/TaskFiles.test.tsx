import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../lib/api'
import type { TaskFile, TaskFiles as TaskFilesData } from '../types'
import { TaskFiles } from './TaskFiles'

vi.mock('../lib/api', () => ({ fetchTaskFiles: vi.fn() }))

const file = (over: Partial<TaskFile>): TaskFile => ({
  path: 'a.py', declared: true, openable: true, reason: null, category: 'python', test: false, ...over,
})
const data = (files: TaskFile[]): TaskFilesData => ({ checkout: '/repo', anchored: true, files })

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('TaskFiles', () => {
  it('renders declared, undeclared and unopenable rows', async () => {
    vi.mocked(api.fetchTaskFiles).mockResolvedValue(data([
      file({}),
      file({ path: 'b.py', declared: false }),
      file({ path: 'c.png', openable: false, reason: 'binary file', category: 'image' }),
    ]))
    render(<TaskFiles taskId={1} onOpen={() => {}} />)
    expect(await screen.findByText('a.py')).toBeTruthy()
    expect(screen.getAllByText('in the commit, not declared')).toHaveLength(1)
    expect(screen.getByText('binary file')).toBeTruthy()
    expect(screen.getByText('c.png').closest('button')).toBeNull()
  })

  it('opens an openable file with its checkout', async () => {
    vi.mocked(api.fetchTaskFiles).mockResolvedValue(data([file({})]))
    const onOpen = vi.fn()
    render(<TaskFiles taskId={1} onOpen={onOpen} />)
    fireEvent.click(await screen.findByText('a.py'))
    expect(onOpen).toHaveBeenCalledWith('a.py', '/repo')
  })

  it('shows a muted line when the fetch fails', async () => {
    vi.mocked(api.fetchTaskFiles).mockRejectedValue(new Error('boom'))
    render(<TaskFiles taskId={1} onOpen={() => {}} />)
    expect(await screen.findByText(/Could not load/)).toBeTruthy()
  })
})
