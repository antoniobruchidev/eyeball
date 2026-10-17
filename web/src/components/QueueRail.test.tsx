import { renderToStaticMarkup } from 'react-dom/server'
import { fireEvent, render as rtlRender, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { QueueRail } from './QueueRail'
import type { Counts, ScreenerInfo, Task } from '../types'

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
    <QueueRail
      tasks={tasks} counts={counts} selectedId={null} onSelect={() => {}}
      screener={null} onScreen={() => {}}
    />,
  )
}

describe('QueueRail', () => {
  it('renders no selection checkboxes without a screener, and does with one', () => {
    for (const [screener, expected] of [[null, 0], [IDLE, 3]] as const) {
      const view = rtlRender(
        <QueueRail
          tasks={[task()]} counts={counts} selectedId={null} onSelect={() => {}}
          screener={screener} onScreen={() => {}}
        />,
      )
      fireEvent.click(view.container.querySelector('.page-head')!)
      expect(view.container.textContent).toContain('Cart badge')
      expect(view.container.querySelectorAll('input[type="checkbox"]').length).toBe(expected)
      view.unmount()
    }
  })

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

function screenerTask(id: number, status = 'pending'): Task {
  return task({
    id, title: `t${id}`, path: `/p${id}`, status: status as Task['status'],
  })
}

const IDLE: ScreenerInfo = { available: true, reason: null, batch: null }
const SCREENER_COUNTS = { pending: 2, passed: 0, failed: 0, archived: 0, screened: 0 }

function renderRail(over: Partial<Parameters<typeof QueueRail>[0]> = {}) {
  const onScreen = vi.fn()
  rtlRender(
    <QueueRail
      tasks={[screenerTask(1), screenerTask(2)]} counts={SCREENER_COUNTS}
      selectedId={null} onSelect={() => {}}
      screener={IDLE} onScreen={onScreen}
      {...over}
    />,
  )
  fireEvent.click(screen.getByText('/p1'))
  fireEvent.click(screen.getByText('/p2'))
  return onScreen
}

describe('screening selection', () => {
  it('shows the button only once something is ticked', () => {
    renderRail()
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
    fireEvent.click(screen.getByLabelText('select task 1'))
    expect(screen.getByText('Eyeball with Claude (1)')).toBeTruthy()
  })

  it('select-all ticks every pending task and dispatches them', () => {
    const onScreen = renderRail()
    fireEvent.click(screen.getByLabelText('select all pending tasks'))
    fireEvent.click(screen.getByText('Eyeball with Claude (2)'))
    expect(onScreen).toHaveBeenCalledWith([1, 2])
  })

  it('ticking a checkbox does not select the task row', () => {
    const onSelect = vi.fn()
    rtlRender(
      <QueueRail tasks={[screenerTask(1)]} counts={SCREENER_COUNTS} selectedId={null}
        onSelect={onSelect} screener={IDLE} onScreen={() => {}} />,
    )
    fireEvent.click(screen.getByText('/p1'))
    fireEvent.click(screen.getByLabelText('select task 1'))
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('a running batch disables the button and marks in-flight rows', () => {
    renderRail({
      screener: {
        available: true, reason: null,
        batch: {
          id: 1, status: 'running', task_ids: [1, 2], done_ids: [1],
          tokens_so_far: 1234, created_at: '', finished_at: null,
          usage: null, cost_usd: null,
        },
      },
    })
    fireEvent.click(screen.getByLabelText('select task 1'))
    const button = screen.getByText(/Eyeball with Claude/) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(screen.getByText(/screening… 1\/2/)).toBeTruthy()
  })

  it('an unavailable screener explains itself', () => {
    renderRail({
      screener: { available: false, reason: 'claude not found on PATH', batch: null },
    })
    fireEvent.click(screen.getByLabelText('select task 1'))
    const button = screen.getByText(/Eyeball with Claude/) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(button.title).toContain('claude not found')
  })

  it('titles the last-run line with the per-task token split', () => {
    rtlRender(
      <QueueRail
        tasks={[screenerTask(1), screenerTask(2)]} counts={SCREENER_COUNTS}
        selectedId={null} onSelect={() => {}}
        screener={{
          available: true, reason: null,
          batch: {
            id: 1, status: 'finished', task_ids: [7, 9], done_ids: [7, 9],
            tokens_so_far: 1000, created_at: '', finished_at: '',
            usage: {
              total_tokens: 1000, context_fill_pct: 12,
              per_task_pct: { '7': 20, '9': 60 },
              overhead_pct: 20,
            },
            cost_usd: 0.02,
          },
        }}
        onScreen={() => {}}
      />,
    )
    const line = screen.getByText(/last run:/)
    expect(line.title).toBe('~20% #7 · ~60% #9 · ~20% overhead')
  })

  it('screened tasks get their own zone', () => {
    rtlRender(
      <QueueRail
        tasks={[screenerTask(1), screenerTask(2, 'screened')]}
        counts={{ ...SCREENER_COUNTS, pending: 1, screened: 1 }}
        selectedId={null} onSelect={() => {}}
        screener={IDLE} onScreen={() => {}}
      />,
    )
    expect(screen.getByText('Screened by Claude')).toBeTruthy()
  })
})

describe('bridge log', () => {
  const finished = (usage: Record<string, unknown>) => ({
    available: true, reason: null,
    batch: {
      id: 9, status: 'finished' as const, task_ids: [1],
      created_at: '', finished_at: '', usage, cost_usd: null,
    },
  })

  it('renders sent messages under a collapsed details element', () => {
    renderRail({
      screener: finished({
        total_tokens: 10, context_fill_pct: 1,
        bridge: [
          { kind: 'listed' },
          { kind: 'sent', to: 'myapp-session', text: 'please start :8082' },
        ],
      }),
    })
    expect(screen.getByText(/bridge: 2 event/)).toBeTruthy()
    expect(screen.getByText(/→ myapp-session: please start :8082/)).toBeTruthy()
  })

  it('renders nothing without bridge traffic', () => {
    renderRail({
      screener: finished({ total_tokens: 10, context_fill_pct: 1 }),
    })
    expect(screen.queryByText(/bridge:/)).toBeNull()
  })

  it('shows the summary as a hover title when present', () => {
    renderRail({
      screener: finished({
        total_tokens: 10, context_fill_pct: 1,
        bridge: [
          { kind: 'sent', to: 'myapp-session', text: 'please start :8082',
            summary: 'bring up :8082' },
        ],
      }),
    })
    const line = screen.getByText(/→ myapp-session: please start :8082/)
    expect(line.title).toBe('bring up :8082')
  })
})

describe('page rows', () => {
  const page = (id: number, path: string, feature: string | null = null) =>
    task({ id, title: `check ${id}`, path, feature })

  function renderPages(tasks: Task[], selectedId: number | null = null) {
    const onSelect = vi.fn()
    const utils = rtlRender(
      <QueueRail tasks={tasks} counts={{ ...SCREENER_COUNTS, pending: tasks.length }}
        selectedId={selectedId} onSelect={onSelect} screener={IDLE} onScreen={() => {}} />,
    )
    return { onSelect, ...utils }
  }

  it('shows one row per page with its count, and expands into its checks', () => {
    renderPages([page(1, '/cart', 'badge'), page(2, '/cart', 'totals'), page(3, '/checkout')])
    const cart = screen.getByText('/cart').closest('button')!
    expect(cart.textContent).toContain('2')
    expect(screen.queryByText('check 1')).toBeNull()
    fireEvent.click(cart)
    expect(screen.getByText('check 1')).toBeTruthy()
    expect(screen.getByText('check 2')).toBeTruthy()
    expect(screen.getByText('badge')).toBeTruthy()
    expect(screen.getByText('totals')).toBeTruthy()
    expect(screen.queryByText('check 3')).toBeNull()
  })

  it("shows each check's id next to its name", () => {
    renderPages([page(12, '/cart')])
    fireEvent.click(screen.getByText('/cart'))
    const row = screen.getByText('check 12').closest('button')!
    expect(row.querySelector('.task-id')?.textContent).toBe('#12')
  })

  it('clicking a check selects it', () => {
    const { onSelect } = renderPages([page(1, '/cart')])
    fireEvent.click(screen.getByText('/cart'))
    fireEvent.click(screen.getByText('check 1'))
    expect(onSelect).toHaveBeenCalledWith(1)
  })

  it('expands the page of a newly selected check', () => {
    const tasks = [page(1, '/cart'), page(2, '/checkout')]
    const { rerender } = renderPages(tasks, 1)
    expect(screen.getByText('check 1')).toBeTruthy()
    expect(screen.queryByText('check 2')).toBeNull()
    rerender(
      <QueueRail tasks={tasks} counts={{ ...SCREENER_COUNTS, pending: 2 }}
        selectedId={2} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />,
    )
    expect(screen.getByText('check 2')).toBeTruthy()
  })

  it("lets the selected check's page be collapsed", () => {
    renderPages([page(1, '/cart')], 1)
    expect(screen.getByText('check 1')).toBeTruthy()
    fireEvent.click(screen.getByText('/cart'))
    expect(screen.queryByText('check 1')).toBeNull()
  })

  it("a page checkbox ticks every pending check on that page", () => {
    renderPages([page(1, '/cart'), page(2, '/cart'), page(3, '/checkout')])
    fireEvent.click(screen.getByLabelText('select page /cart'))
    expect(screen.getByText('Eyeball with Claude (2)')).toBeTruthy()
    expect((screen.getByLabelText('select page /cart') as HTMLInputElement).checked).toBe(true)
    fireEvent.click(screen.getByLabelText('select page /cart'))
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
  })
})

describe('the selected check stays in view', () => {
  const at = (id: number, path: string, status: Task['status'] = 'pending') =>
    task({ id, title: `check ${id}`, path, status, note: status === 'failed' ? 'x' : null })

  function rail(tasks: Task[], selectedId: number) {
    return (
      <QueueRail tasks={tasks} counts={{ ...SCREENER_COUNTS, pending: 1, failed: 1, passed: 1 }}
        selectedId={selectedId} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />
    )
  }

  it('re-expands a page the human collapsed when j moves to another check on it', () => {
    const tasks = [at(1, '/cart'), at(2, '/cart')]
    const { rerender } = rtlRender(rail(tasks, 1))
    fireEvent.click(screen.getByText('/cart'))
    expect(screen.queryByText('check 1')).toBeNull()
    rerender(rail(tasks, 2))
    expect(screen.getByText('check 2')).toBeTruthy()
  })

  it('opens a closed zone when the selection lands in it', () => {
    const tasks = [at(1, '/cart'), at(2, '/broken', 'failed')]
    const { rerender } = rtlRender(rail(tasks, 1))
    expect(screen.queryByText('check 2')).toBeNull()
    rerender(rail(tasks, 2))
    expect(screen.getByText('check 2')).toBeTruthy()
  })

  it('clears a Verified filter that would hide the selection', () => {
    const tasks = [at(1, '/cart'), at(3, '/done', 'passed')]
    const { rerender } = rtlRender(rail(tasks, 1))
    fireEvent.click(screen.getByText('Verified'))
    fireEvent.change(screen.getByLabelText('filter verified tasks'), { target: { value: 'nomatch' } })
    rerender(rail(tasks, 3))
    expect(screen.getByText('check 3')).toBeTruthy()
  })
})

describe('QueueRail role tags', () => {
  function tagsFor(roleTags: 'all' | 'one') {
    const view = rtlRender(
      <QueueRail
        tasks={[task({ id: 1, role: 'admin' }), task({ id: 2, role: null })]}
        counts={counts} selectedId={1} onSelect={() => {}}
        screener={null} onScreen={() => {}} roleTags={roleTags}
      />,
    )
    const text = view.container.textContent ?? ''
    view.unmount()
    return text
  }
  it('tags each role row under All', () => {
    const text = tagsFor('all')
    expect(text).toContain('admin')
    expect(text).not.toContain('any role')
  })
  it('tags role-less rows under a single role', () => {
    expect(tagsFor('one')).toContain('any role')
  })
  it('tags a paid row whatever the role view', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, paid: true })]} counts={counts} selectedId={1}
        onSelect={() => {}} screener={null} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.role-tag--paid')?.textContent).toBe('paid')
  })
  it('renders the header slot first', () => {
    const view = rtlRender(
      <QueueRail tasks={[]} counts={counts} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} header={<div data-testid="picker" />} />,
    )
    expect(view.container.querySelector('nav')!.firstElementChild!.getAttribute('data-testid')).toBe('picker')
  })
})

describe('QueueRail probes', () => {
  it('tags a probe row and gives it no screener checkbox', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, kind: 'probe' }), task({ id: 2 })]} counts={counts}
        selectedId={1} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.role-tag--probe')?.textContent).toBe('probe')
    expect(view.container.querySelector('[aria-label="select task 1"]')).toBeNull()
    expect(view.container.querySelector('[aria-label="select task 2"]')).not.toBeNull()
  })

  it('shows no select-all when only probes are pending', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, kind: 'probe' })]} counts={counts}
        selectedId={1} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('[aria-label="select all pending tasks"]')).toBeNull()
  })

  it('renders a Share button per page group for the owner and none otherwise', () => {
    const tasks = [task(), task({ id: 3, path: '/cart' }), task({ id: 4, path: '/home' })]
    const owner = rtlRender(
      <QueueRail tasks={tasks} counts={counts} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} canShare onShared={() => {}} />,
    )
    expect(owner.getAllByRole('button', { name: /^Share page .* with testers$/ })).toHaveLength(2)
    owner.unmount()
    const tester = rtlRender(
      <QueueRail tasks={tasks} counts={counts} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} />,
    )
    expect(tester.queryAllByRole('button', { name: /with testers$/ })).toHaveLength(0)
  })
})
