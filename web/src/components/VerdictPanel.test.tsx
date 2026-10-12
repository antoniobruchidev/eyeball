import { createRef } from 'react'
import type { ReactNode } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { VerdictPanel } from './VerdictPanel'
import type { VerdictPanelHandle } from './VerdictPanel'
import type { Task } from '../types'

const mk = (over: Partial<Task> = {}): Task => ({
  id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'The badge shows the count.',
  status: 'pending', note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

function renderPanel(task: Task, onVerdict = vi.fn(async () => {}), children?: ReactNode) {
  render(
    <VerdictPanel task={task} onVerdict={onVerdict} onArchive={async () => {}}
      noteRef={createRef<HTMLTextAreaElement>()}>
      {children}
    </VerdictPanel>,
  )
  return onVerdict
}

describe('VerdictPanel', () => {
  it('labels a pass note as a pass note', () => {
    renderPanel(mk({ status: 'passed', note: 'tight spacing' }))
    expect(screen.getByText(/Passed — note:/)).toBeTruthy()
    expect(screen.queryByText(/Failed:/)).toBeNull()
  })

  it('labels a failure note as a failure', () => {
    renderPanel(mk({ status: 'failed', note: 'badge overlaps' }))
    expect(screen.getByText(/Failed:/).textContent).toContain('badge overlaps')
  })

  it('shows why a reopened task came back', () => {
    renderPanel(mk({ status: 'pending', note: 'broken\nreopened: fixed the overlap' }))
    expect(screen.getByText(/Earlier notes:/).textContent).toContain('reopened: fixed the overlap')
  })

  it('does not assume the note is a failure', () => {
    renderPanel(mk())
    expect(screen.getByPlaceholderText('Note for the agent (required to fail, optional to pass).'))
      .toBeTruthy()
  })

  it('renders what the caller puts in its body', () => {
    renderPanel(mk(), undefined, <a href="/x">Open /cart ↗</a>)
    expect(screen.getByText('Open /cart ↗')).toBeTruthy()
  })

  // Passes before and after this task: it pins that the panel already sends
  // the note with a pass, which the server change in Task 1 now keeps.
  it('sends the note with a pass', () => {
    const onVerdict = renderPanel(mk())
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'tight spacing' } })
    fireEvent.click(screen.getByText('Pass'))
    expect(onVerdict).toHaveBeenCalledWith('pass', 'tight spacing')
  })

  it('passes through its handle with the drafted note, as the p key does', () => {
    const onVerdict = vi.fn(async () => {})
    const handle = createRef<VerdictPanelHandle>()
    render(
      <VerdictPanel ref={handle} task={mk()} onVerdict={onVerdict} onArchive={async () => {}}
        noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'a bit tight' } })
    act(() => handle.current!.pass())
    expect(onVerdict).toHaveBeenCalledWith('pass', 'a bit tight')
  })

  it('hides archive when it may not archive', () => {
    render(
      <VerdictPanel task={mk()} onVerdict={vi.fn(async () => {})} onArchive={async () => {}}
        noteRef={createRef<HTMLTextAreaElement>()} canArchive={false} />,
    )
    expect(screen.queryByText(/archive/i)).toBeNull()
  })

  it('says when the verdict was a tester\u2019s', () => {
    renderPanel(mk({ status: 'passed', verdict_by: 'tester' }))
    expect(screen.getByText('Verdict by a tester')).toBeTruthy()
  })

  it('says when the verdict was the probe token\u2019s', () => {
    renderPanel(mk({ status: 'failed', verdict_by: 'probe' }))
    expect(screen.getByText('Verdict by the probe token')).toBeTruthy()
  })

  it('says nothing for a human verdict', () => {
    renderPanel(mk({ status: 'passed', verdict_by: 'human' }))
    expect(screen.queryByText('Verdict by a tester')).toBeNull()
  })

  it('names the role when roles are on', () => {
    render(
      <VerdictPanel task={mk({ role: 'admin' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} showRole />,
    )
    expect(screen.getByText('Role: admin')).toBeTruthy()
  })

  it('says any role for a role-less check when roles are on, and nothing when off', () => {
    const { unmount } = render(
      <VerdictPanel task={mk({ role: null })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} showRole />,
    )
    expect(screen.getByText('Any role')).toBeTruthy()
    unmount()
    render(
      <VerdictPanel task={mk({ role: 'admin' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.queryByText('Role: admin')).toBeNull()
  })

  it('says Paid tier on a paid check, even with roles off', () => {
    render(
      <VerdictPanel task={mk({ paid: true })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.getByText('Paid tier')).toBeTruthy()
  })

  it('tells the human a probe runs in a desktop browser console', () => {
    render(
      <VerdictPanel task={mk({ kind: 'probe' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.getByText('Probe — run it in a desktop browser’s developer console')).toBeTruthy()
  })
})
