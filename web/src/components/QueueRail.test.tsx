import { renderToStaticMarkup } from 'react-dom/server'
import { cleanup, fireEvent, render as rtlRender, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import { QueueRail } from './QueueRail'
import type { Declaration } from '../lib/groups'
import { loadRoutes, saveRoutes } from '../lib/queuePrefs'
import type { ScreenerInfo, Task } from '../types'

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
      tasks={tasks} selectedId={null} onSelect={() => {}}
      screener={null} onScreen={() => {}}
    />,
  )
}

describe('QueueRail', () => {
  it('renders no selection checkboxes without a screener, and does with one', () => {
    for (const [screener, expected] of [[null, 0], [IDLE, 2]] as const) {
      const view = rtlRender(
        <QueueRail
          tasks={[task()]} selectedId={null} onSelect={() => {}}
          screener={screener} onScreen={() => {}}
        />,
      )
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

function renderRail(over: Partial<Parameters<typeof QueueRail>[0]> = {}) {
  const onScreen = vi.fn()
  rtlRender(
    <QueueRail
      tasks={[screenerTask(1), screenerTask(2)]}
      selectedId={null} onSelect={() => {}}
      screener={IDLE} onScreen={onScreen}
      {...over}
    />,
  )
  return onScreen
}

describe('screening selection', () => {
  it('shows the button only once something is ticked', () => {
    renderRail()
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
    fireEvent.click(screen.getByLabelText('select task 1'))
    expect(screen.getByText('Eyeball with Claude (1)')).toBeTruthy()
  })

  it('the select-all ticks every pending task and dispatches them', () => {
    const onScreen = renderRail()
    fireEvent.click(screen.getByLabelText('select all pending tasks'))
    fireEvent.click(screen.getByText('Eyeball with Claude (2)'))
    expect(onScreen).toHaveBeenCalledWith([1, 2])
  })

  it('ticking a checkbox does not select the task row', () => {
    const onSelect = vi.fn()
    rtlRender(
      <QueueRail tasks={[screenerTask(1)]} selectedId={null}
        onSelect={onSelect} screener={IDLE} onScreen={() => {}} />,
    )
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
        tasks={[screenerTask(1), screenerTask(2)]}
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


const SCREEN = { screener: IDLE, onScreen: () => {} }
const tiered: Declaration = { tiers: ['free', 'pro'], roles: ['admin', 'staff'], duties: {} }
const gym: Declaration = {
  tiers: ['free', 'pro'], roles: [], duties: { bookings: 'free', classes: 'free' },
}

afterEach(() => { cleanup(); localStorage.clear() })

function Harness(props: { tasks: Task[]; decl?: Declaration; selectedId?: number | null }) {
  const [routes, setRoutes] = useState(loadRoutes)
  return (
    <QueueRail
      tasks={props.tasks} decl={props.decl} selectedId={props.selectedId ?? null}
      onSelect={() => {}} screener={null} onScreen={() => {}}
      routes={routes} onRoutes={next => { setRoutes(next); saveRoutes(next) }}
    />
  )
}

describe('tier and who headings', () => {
  it('renders tier headings and who sub-headings from the declaration', () => {
    rtlRender(
      <QueueRail
        tasks={[
          task({ id: 1, title: 'a', tier: 'free', role: 'admin' }),
          task({ id: 2, title: 'b', tier: 'pro', role: null }),
          task({ id: 3, title: 'c', tier: null, role: 'zed' }),
        ]}
        decl={tiered} selectedId={null} onSelect={() => {}} screener={null} onScreen={() => {}}
      />,
    )
    const heads = [...document.querySelectorAll('.tier-head')].map(h => h.textContent)
    expect(heads).toEqual(['Any tier', 'free', 'pro'])
    expect(screen.getByText('admin')).toBeTruthy()
    expect(screen.getByText('zed (undeclared)')).toBeTruthy()
    expect(screen.getByText('Anyone')).toBeTruthy()
  })

  it('labels a group by its duties, never a persona', () => {
    rtlRender(
      <QueueRail
        tasks={[
          task({ id: 1, tier: 'free', duties: ['bookings', 'classes'] }),
          task({ id: 2, tier: 'free', duties: null }),
        ]}
        decl={gym} selectedId={null} onSelect={() => {}} screener={null} onScreen={() => {}}
      />,
    )
    expect(screen.getByText('employee with bookings + classes duties')).toBeTruthy()
    expect(screen.getByText('Anyone in the workplace')).toBeTruthy()
  })

  it('renders no group heading when nothing is declared', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1 }), task({ id: 2 })]} selectedId={null}
        onSelect={() => {}} screener={null} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.tier-head')).toBeNull()
    expect(view.container.querySelector('.who-head')).toBeNull()
    expect(view.container.textContent).toContain('Cart badge')
  })

  it('shows no redundant Anyone under a tier when no roles or duties are declared', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, tier: 'pro' })]}
        decl={{ tiers: ['free', 'pro'], roles: [], duties: {} }}
        selectedId={null} onSelect={() => {}} screener={null} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.tier-head')?.textContent).toBe('pro')
    expect(view.container.textContent).not.toContain('Anyone')
    expect(view.container.querySelector('.who-name')).toBeNull()
  })

  it('collapses a who-group on click and remembers it', () => {
    const tasks = [task({ id: 1, title: 'one', role: 'admin' }), task({ id: 2, title: 'two', role: 'staff' })]
    const view = rtlRender(<Harness tasks={tasks} decl={tiered} />)
    fireEvent.click(screen.getByRole('button', { name: /^admin/ }))
    expect(screen.queryByText('one')).toBeNull()
    expect(screen.getByText('two')).toBeTruthy()
    const saved = JSON.parse(localStorage.getItem('eyeball.collapsed')!)
    expect(saved).toHaveLength(1)
    view.unmount()
    rtlRender(<Harness tasks={tasks} decl={tiered} />)
    expect(screen.queryByText('one')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /^admin/ }))
    expect(screen.getByText('one')).toBeTruthy()
  })

  it('opens a collapsed group when the selection lands in it', () => {
    localStorage.setItem('eyeball.collapsed', JSON.stringify(['who:tier:*|admin']))
    const tasks = [task({ id: 1, title: 'one', role: 'admin' }), task({ id: 2, title: 'two', role: 'staff' })]
    const view = rtlRender(<Harness tasks={tasks} decl={tiered} selectedId={2} />)
    expect(screen.queryByText('one')).toBeNull()
    view.rerender(<Harness tasks={tasks} decl={tiered} selectedId={1} />)
    expect(screen.getByText('one')).toBeTruthy()
  })
})

describe('route chips', () => {
  const tasks = [
    task({ id: 1, title: 'bill', path: '/billing' }),
    task({ id: 2, title: 'cart', path: '/cart', role: 'staff' }),
    task({ id: 3, title: 'bill2', path: '/billing', role: 'staff' }),
  ]

  it('hides checks on other routes in every group, restores, and All clears', () => {
    rtlRender(<Harness tasks={tasks} decl={tiered} />)
    const chip = screen.getByRole('button', { name: /^\/billing/ })
    fireEvent.click(chip)
    expect(screen.queryByText('cart')).toBeNull()
    expect(screen.getByText('bill')).toBeTruthy()
    expect(screen.getByText('bill2')).toBeTruthy()
    expect(JSON.parse(localStorage.getItem('eyeball.routes')!)).toEqual(['path:/billing'])
    fireEvent.click(chip)
    expect(screen.getByText('cart')).toBeTruthy()
    fireEvent.click(chip)
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    expect(screen.getByText('cart')).toBeTruthy()
    expect(localStorage.getItem('eyeball.routes')).toBeNull()
  })

  it('has no chip bar with a single route', () => {
    rtlRender(<Harness tasks={[tasks[0]]} />)
    expect(screen.queryByRole('button', { name: 'All' })).toBeNull()
  })
})

describe('check rows', () => {
  const rows = (tasks: Task[], selectedId: number | null = null, onSelect = vi.fn()) =>
    rtlRender(<QueueRail tasks={tasks} selectedId={selectedId} onSelect={onSelect} {...SCREEN} />)

  it("shows each check's path and id, and selects on click", () => {
    const onSelect = vi.fn()
    rows([task({ id: 12, title: 'check 12', path: '/cart', feature: 'badge' })], null, onSelect)
    const row = screen.getByText('check 12').closest('button')!
    expect(row.querySelector('.task-id')?.textContent).toBe('#12')
    expect(row.textContent).toContain('/cart')
    expect(row.textContent).toContain('badge')
    fireEvent.click(row)
    expect(onSelect).toHaveBeenCalledWith(12)
  })

  it("a who-group checkbox ticks that group's pending checks, not probes", () => {
    rtlRender(
      <QueueRail
        tasks={[
          task({ id: 1, role: 'admin' }), task({ id: 2, role: 'admin', kind: 'probe' }),
          task({ id: 3, role: 'admin' }), task({ id: 4, role: 'staff' }),
        ]}
        decl={tiered} selectedId={null} onSelect={() => {}} {...SCREEN}
      />,
    )
    fireEvent.click(screen.getByLabelText('select all pending in admin'))
    expect(screen.getByText('Eyeball with Claude (2)')).toBeTruthy()
    expect((screen.getByLabelText('select task 3') as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText('select task 4') as HTMLInputElement).checked).toBe(false)
    fireEvent.click(screen.getByLabelText('select all pending in admin'))
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
  })

  it('shows no group checkbox for a group of only probes', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, kind: 'probe' })]} selectedId={1} onSelect={() => {}} {...SCREEN} />,
    )
    expect(view.container.querySelector('[aria-label="select all pending tasks"]')).toBeNull()
  })

  it('marks a probe and a paid check, and gives a probe no checkbox', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, kind: 'probe' }), task({ id: 2, paid: true })]}
        selectedId={1} onSelect={() => {}} {...SCREEN} />,
    )
    expect(view.container.querySelector('.role-tag--probe')?.textContent).toBe('probe')
    expect(view.container.querySelector('.role-tag--paid')?.textContent).toBe('paid')
    expect(view.container.querySelector('[aria-label="select task 1"]')).toBeNull()
    expect(view.container.querySelector('[aria-label="select task 2"]')).not.toBeNull()
  })

  it('renders a Share button per who-group for the owner and none otherwise', () => {
    const tasks = [task({ id: 1, role: 'admin' }), task({ id: 2, role: 'staff' }), task({ id: 3, role: 'staff' })]
    const owner = rtlRender(
      <QueueRail tasks={tasks} decl={tiered} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} canShare onShared={() => {}} />,
    )
    expect(owner.getAllByRole('button', { name: /^Share .* with testers$/ })).toHaveLength(2)
    owner.unmount()
    const tester = rtlRender(
      <QueueRail tasks={tasks} decl={tiered} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} />,
    )
    expect(tester.queryAllByRole('button', { name: /with testers$/ })).toHaveLength(0)
  })

  it('opens a closed zone when the selection lands in it', () => {
    const at = (id: number, status: Task['status']) =>
      task({ id, title: `check ${id}`, status, note: status === 'failed' ? 'x' : null })
    const tasks = [at(1, 'pending'), at(2, 'failed')]
    const view = rtlRender(<QueueRail tasks={tasks} selectedId={1} onSelect={() => {}} {...SCREEN} />)
    expect(screen.queryByText('check 2')).toBeNull()
    view.rerender(<QueueRail tasks={tasks} selectedId={2} onSelect={() => {}} {...SCREEN} />)
    expect(screen.getByText('check 2')).toBeTruthy()
  })

  it('searches Verified across groups and clears a filter that would hide the selection', () => {
    const at = (id: number, status: Task['status'], role: string) =>
      task({ id, title: `check ${id}`, status, role })
    const tasks = [at(1, 'pending', 'admin'), at(3, 'passed', 'staff')]
    const view = rtlRender(<QueueRail tasks={tasks} decl={tiered} selectedId={1} onSelect={() => {}} {...SCREEN} />)
    fireEvent.click(screen.getByText('Verified'))
    fireEvent.change(screen.getByLabelText('filter verified tasks'), { target: { value: 'nomatch' } })
    expect(screen.getByText(/No verified task matches/)).toBeTruthy()
    view.rerender(<QueueRail tasks={tasks} decl={tiered} selectedId={3} onSelect={() => {}} {...SCREEN} />)
    expect(screen.getByText('check 3')).toBeTruthy()
  })
})
