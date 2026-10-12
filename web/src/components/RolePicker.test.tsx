import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RolePicker } from './RolePicker'

const roles = [
  { name: 'guest', undeclared: false },
  { name: 'old', undeclared: true },
]

describe('RolePicker', () => {
  it('renders nothing without roles', () => {
    const { container } = render(
      <RolePicker roles={[]} pick={null} count={() => 0} onPick={() => {}} />,
    )
    expect(container.innerHTML).toBe('')
  })

  it('shows All and each role with its count, marking the pick', () => {
    render(<RolePicker roles={roles} pick="guest"
      count={p => (p === null ? 5 : p === 'guest' ? 3 : 1)} onPick={() => {}} />)
    expect(screen.getByRole('button', { name: /All\s*5/ }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: /guest\s*3/ }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: /old\s*1/ }).getAttribute('title')).toBe('undeclared role')
  })

  it('reports a pick, with null for All', () => {
    const onPick = vi.fn()
    render(<RolePicker roles={roles} pick="guest" count={() => 0} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /All/ }))
    fireEvent.click(screen.getByRole('button', { name: /old/ }))
    expect(onPick.mock.calls).toEqual([[null], ['old']])
  })
})
