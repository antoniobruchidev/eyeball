import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { QueueRail } from './QueueRail'
import type { Counts, Task } from '../types'

const counts: Counts = { pending: 2, passed: 0, failed: 0, archived: 0, screened: 0 }

function task(over: Partial<Task> = {}): Task {
  return {
    id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'w',
    status: 'pending', note: null, feature: null, priority: 'normal',
    branch: null, commit_sha: null, files: [],
    created_at: '', updated_at: '', resolved_at: null,
    previews: [], verdict_preview_id: null, screenings: [],
    ...over,
  }
}

const preview = (over: Partial<Task> = {}) => task({
  id: 2, title: 'Banner palette', path: '(hosted preview)',
  previews: [{ id: 9, task_id: 2, version: 1, created_at: '' }],
  ...over,
})

function render(tasks: Task[]) {
  return renderToStaticMarkup(
    <QueueRail tasks={tasks} counts={counts} selectedId={null} onSelect={() => {}} />,
  )
}

describe('QueueRail', () => {
  it('marks a preview row with a badge', () => {
    expect(render([preview()])).toContain('>preview<')
  })

  it('does not render the placeholder path a preview carries', () => {
    // The bug: `(hosted preview)` sat in the slot meant for routes, so it
    // read as a broken path. Paired with a positive assertion, because a
    // bare not.toContain passes when the component renders nothing.
    const markup = render([preview()])
    expect(markup).toContain('Banner palette')
    expect(markup).not.toContain('(hosted preview)')
  })

  it('leaves an ordinary route task showing its path and no badge', () => {
    const markup = render([task()])
    expect(markup).toContain('/cart')
    expect(markup).not.toContain('>preview<')
  })
})
