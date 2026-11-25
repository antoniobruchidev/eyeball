import { renderToStaticMarkup } from 'react-dom/server'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FloatingWindow } from './FloatingWindow'

const rect = { x: 100, y: 50, w: 400, h: 300 }
const bounds = () => ({ w: 1600, h: 900 })

function props(over = {}) {
  return {
    title: 'Queue', rect, z: 3, bounds,
    onFocus: vi.fn(), onClose: vi.fn(), onRect: vi.fn(), onGesture: vi.fn(),
    ...over,
  }
}

describe('FloatingWindow', () => {
  it('sits at its rect and stacking order', () => {
    const html = renderToStaticMarkup(<FloatingWindow {...props()}>body</FloatingWindow>)
    expect(html).toContain('left:100px')
    expect(html).toContain('top:50px')
    expect(html).toContain('width:400px')
    expect(html).toContain('z-index:3')
  })

  it('zooms its content only when asked', () => {
    expect(renderToStaticMarkup(<FloatingWindow {...props({ zoom: 1.25 })}>x</FloatingWindow>))
      .toContain('zoom:1.25')
    expect(renderToStaticMarkup(<FloatingWindow {...props()}>x</FloatingWindow>))
      .not.toContain('zoom')
  })

  it('collapses without starting a drag', () => {
    const p = props()
    render(<FloatingWindow {...p}>x</FloatingWindow>)
    const button = screen.getByRole('button', { name: 'Collapse Queue' })
    fireEvent.pointerDown(button, { button: 0, clientX: 0, clientY: 0 })
    fireEvent.click(button)
    expect(p.onClose).toHaveBeenCalledOnce()
    expect(p.onGesture).not.toHaveBeenCalled()
  })

  it('comes to the front when clicked anywhere', () => {
    const p = props()
    render(<FloatingWindow {...p}><p>inside</p></FloatingWindow>)
    fireEvent.pointerDown(screen.getByText('inside'), { button: 0 })
    expect(p.onFocus).toHaveBeenCalled()
  })

  it('drags by the title bar, clamped, and reports the gesture', () => {
    const p = props()
    render(<FloatingWindow {...p}>x</FloatingWindow>)
    fireEvent.pointerDown(screen.getByText('Queue'), { button: 0, clientX: 10, clientY: 10 })
    expect(p.onGesture).toHaveBeenLastCalledWith(true)
    fireEvent.pointerMove(window, { clientX: 40, clientY: -500, buttons: 1 })
    expect(p.onRect).toHaveBeenLastCalledWith({ x: 130, y: 0, w: 400, h: 300 })
    fireEvent.pointerUp(window)
    expect(p.onGesture).toHaveBeenLastCalledWith(false)
  })
})

describe('FloatingWindow when docked', () => {
  it('keeps its content mounted but out of sight', () => {
    const html = renderToStaticMarkup(
      <FloatingWindow {...props({ hidden: true })}><textarea defaultValue="draft" /></FloatingWindow>,
    )
    expect(html).toContain('display:none')
    expect(html).toContain('draft')
  })
})

describe('FloatingWindow when a drag is interrupted', () => {
  it('ends the gesture on pointercancel', () => {
    const p = props()
    render(<FloatingWindow {...p}>x</FloatingWindow>)
    fireEvent.pointerDown(screen.getByText('Queue'), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerCancel(window)
    expect(p.onGesture).toHaveBeenLastCalledWith(false)
    fireEvent.pointerMove(window, { clientX: 300, clientY: 300, buttons: 1 })
    expect(p.onRect).not.toHaveBeenCalled()
  })

  it('ends the gesture when the button was released somewhere it never saw', () => {
    const p = props()
    render(<FloatingWindow {...p}>x</FloatingWindow>)
    fireEvent.pointerDown(screen.getByText('Queue'), { button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerMove(window, { clientX: 300, clientY: 300, buttons: 0 })
    expect(p.onGesture).toHaveBeenLastCalledWith(false)
    expect(p.onRect).not.toHaveBeenCalled()
  })
})

describe('FloatingWindow when its content throws', () => {
  function Bomb({ armed }: { armed: { current: boolean } }): never | string {
    if (armed.current) throw new Error('e.split is not a function')
    return 'recovered'
  }

  it('keeps the window, says what broke, and tries again on request', () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const armed = { current: true }
    const p = props()
    render(
      <>
        <FloatingWindow {...p}><Bomb armed={armed} /></FloatingWindow>
        <FloatingWindow {...props({ title: 'Room' })}>still here</FloatingWindow>
      </>,
    )
    expect(screen.getByText('still here')).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toContain('e.split is not a function')
    fireEvent.click(screen.getByRole('button', { name: 'Collapse Queue' }))
    expect(p.onClose).toHaveBeenCalledOnce()

    armed.current = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(screen.getByText('recovered')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
    quiet.mockRestore()
  })
})
