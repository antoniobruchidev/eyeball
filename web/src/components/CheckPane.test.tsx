import { createRef } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CheckPane } from './CheckPane'
import type { VerdictPanelHandle } from './VerdictPanel'
import type { Task } from '../types'

vi.mock('../lib/api', () => ({
  fetchScreeningShot: vi.fn(() => new Promise<string>(() => {})),
}))

const mk = (over: Partial<Task> = {}): Task => ({
  id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'The badge shows the count.',
  status: 'pending', note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

const screening = {
  id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong' as const,
  summary: 'Contrast too low.', findings: [{ text: 'Banner text is unreadable', screenshot: null }],
  preview_version: null, url: null, commit_sha: null, created_at: '',
}

function renderPane(task: Task | null, empty = 'Pick a check to verdict it.') {
  render(
    <CheckPane task={task} empty={empty} src="http://localhost:3000/cart"
      onVerdict={async () => {}} onArchive={async () => {}}
      noteRef={createRef<HTMLTextAreaElement>()} verdictRef={createRef<VerdictPanelHandle>()} />,
  )
}

describe('CheckPane', () => {
  it('asks for a pick when nothing is selected', () => {
    renderPane(null)
    expect(screen.getByText('Pick a check to verdict it.')).toBeTruthy()
  })

  it('shows the verdict and the Open link for a page check', () => {
    renderPane(mk())
    expect(screen.getByText('The badge shows the count.')).toBeTruthy()
    expect(screen.getByText(/Open \/cart/)).toBeTruthy()
    expect(screen.getByText('Pass')).toBeTruthy()
  })

  it('puts the screening report above the verdict, and adopt fills the note', () => {
    renderPane(mk({ screenings: [screening] as Task['screenings'] }))
    const report = screen.getByText('Contrast too low.')
    const check = screen.getByText('The badge shows the count.')
    expect(report.compareDocumentPosition(check) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(screen.getByText('adopt into fail note'))
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value)
      .toBe('Banner text is unreadable')
  })

  it('has no Open link for a preview', () => {
    renderPane(mk({
      path: '(hosted preview)',
      previews: [{ id: 9, task_id: 1, version: 1, created_at: '' }],
    }))
    expect(screen.queryByText(/Open /)).toBeNull()
    expect(screen.getByText('Pass')).toBeTruthy()
  })
})
