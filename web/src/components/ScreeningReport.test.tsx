import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ScreeningReport } from './ScreeningReport'
import type { Task } from '../types'

vi.mock('../lib/api', () => ({
  fetchScreeningShot: vi.fn(() => new Promise<string>(() => {})),
}))

function withScreenings(screenings: Task['screenings']): Task {
  return {
    id: 1, title: 't', path: '/p', what_to_check: 'w', status: 'pending',
    note: null, feature: null, priority: 'normal', branch: null,
    commit_sha: null, files: [], created_at: '', updated_at: '',
    resolved_at: null, previews: [], verdict_preview_id: null, screenings,
  } as Task
}

describe('ScreeningReport', () => {
  it('renders nothing without a screening', () => {
    const { container } = render(
      <ScreeningReport task={withScreenings([])} onAdopt={() => {}} />,
    )
    expect(container.firstChild).toBeNull()
  })

  it('shows the latest screening only', () => {
    render(
      <ScreeningReport
        task={withScreenings([
          { id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong',
            summary: 'old report', findings: [], preview_version: null,
            url: null, commit_sha: null, created_at: '' },
          { id: 2, task_id: 1, batch_id: 2, verdict: 'looks_right',
            summary: 'new report', findings: [], preview_version: null,
            url: null, commit_sha: null, created_at: '' },
        ])}
        onAdopt={() => {}}
      />,
    )
    expect(screen.getByText('Claude: looks right')).toBeTruthy()
    expect(screen.getByText('new report')).toBeTruthy()
    expect(screen.queryByText('old report')).toBeNull()
  })

  it('adopting a finding hands its text to the caller', () => {
    const onAdopt = vi.fn()
    render(
      <ScreeningReport
        task={withScreenings([
          { id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong',
            summary: 's',
            findings: [{ text: 'overlap at 375px', screenshot: null }],
            preview_version: null, url: null, commit_sha: null,
            created_at: '' },
        ])}
        onAdopt={onAdopt}
      />,
    )
    fireEvent.click(screen.getByText('adopt into fail note'))
    expect(onAdopt).toHaveBeenCalledWith('overlap at 375px')
  })
})
