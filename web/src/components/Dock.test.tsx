import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Dock } from './Dock'

describe('Dock', () => {
  it('shows a badge only when there is something to do', () => {
    render(<Dock
      items={[{ id: 'queue', title: 'Queue', badge: 3 }, { id: 'preview', title: 'Preview', badge: 0 }]}
      open={[]} onActivate={() => {}}
    />)
    expect(screen.getByRole('button', { name: /Queue/ }).textContent).toContain('3')
    expect(screen.getByRole('button', { name: /Preview/ }).querySelector('.dock-badge')).toBeNull()
  })

  it('has a dot on what waits for an answer', () => {
    render(<Dock
      items={[{ id: 'claude', title: 'Claude', waiting: true }, { id: 'queue', title: 'Queue', waiting: false }]}
      open={[]} onActivate={() => {}}
    />)
    const dots = screen.getAllByRole('img', { name: 'waits for your answer' })
    expect(dots.map(dot => dot.closest('button')?.textContent)).toEqual(['Claude'])
  })

  it('marks open panels and activates on click', () => {
    const onActivate = vi.fn()
    render(<Dock items={[{ id: 'services', title: 'Services' }]} open={['services']} onActivate={onActivate} />)
    const chip = screen.getByRole('button', { name: 'Services' })
    expect(chip.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(chip)
    expect(onActivate).toHaveBeenCalledWith('services')
  })

  it('disables a chip with its reason as the tooltip', () => {
    render(<Dock
      items={[{ id: 'preview', title: 'Preview', disabled: true, hint: 'This task has no preview' }]}
      open={[]} onActivate={() => {}}
    />)
    const chip = screen.getByRole('button', { name: /Preview/ }) as HTMLButtonElement
    expect(chip.disabled).toBe(true)
    expect(chip.title).toBe('This task has no preview')
  })
})
