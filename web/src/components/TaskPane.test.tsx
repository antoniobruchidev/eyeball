import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { TaskPane } from './TaskPane'
import type { Task } from '../types'

function task(over: Partial<Task> = {}): Task {
  return {
    id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'Badge updates',
    status: 'pending', note: null, feature: null, priority: 'normal',
    branch: 'main', commit_sha: 'abcdef1234567890', files: [],
    created_at: '', updated_at: '', resolved_at: null,
    previews: [], verdict_preview_id: null, screenings: [],
    ...over,
  }
}

describe('TaskPane', () => {
  it('frames nothing at all', () => {
    const markup = renderToStaticMarkup(
      <TaskPane src="http://localhost:3000/cart" task={task()} />,
    )

    expect(markup).not.toContain('<iframe')
  })

  it('opens the page under review in a real tab', () => {
    const markup = renderToStaticMarkup(
      <TaskPane src="http://localhost:3000/cart" task={task()} />,
    )

    expect(markup).toContain('href="http://localhost:3000/cart"')
    expect(markup).toContain('target="_blank"')
    expect(markup).toContain('rel="noreferrer"')
  })

  it('copes with a restricted task that has no branch, commit or files', () => {
    const markup = renderToStaticMarkup(
      <TaskPane src="http://localhost:3000/cart"
        task={task({ branch: undefined, commit_sha: undefined, files: undefined } as unknown as Partial<Task>)} />,
    )
    expect(markup).not.toContain('filed on')
  })
})
