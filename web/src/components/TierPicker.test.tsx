import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TierPicker } from './TierPicker'

describe('TierPicker', () => {
  it('shows All tiers, Free and Paid with counts, marking the pick', () => {
    render(<TierPicker tier="paid"
      count={t => (t === null ? 4 : t === 'free' ? 3 : 1)} onPick={() => {}} />)
    expect(screen.getByRole('button', { name: /All tiers\s*4/ }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: /Free\s*3/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Paid\s*1/ }).getAttribute('aria-pressed')).toBe('true')
  })

  it('reports a pick, with null for All', () => {
    const onPick = vi.fn()
    render(<TierPicker tier={null} count={() => 0} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /Free/ }))
    fireEvent.click(screen.getByRole('button', { name: /All tiers/ }))
    expect(onPick.mock.calls).toEqual([['free'], [null]])
  })
})
