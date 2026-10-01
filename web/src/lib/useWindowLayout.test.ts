import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { useWindowLayout } from './useWindowLayout'

const noCanvas = { current: null }

afterEach(() => window.localStorage.clear())

describe('useWindowLayout', () => {
  it('keeps a collapsed panel mounted once it has been opened', () => {
    const { result } = renderHook(() => useWindowLayout(noCanvas))
    act(() => result.current.open('services'))
    act(() => result.current.close('services'))
    expect(result.current.layout.open).toEqual([])
    expect(result.current.mounted).toEqual(['services'])
  })

  it('never rewrites the saved layout when the browser shrinks', () => {
    window.localStorage.setItem('eyeball.layout', JSON.stringify({
      v: 2, open: ['services'], order: [], rects: { services: { x: 900, y: 500, w: 900, h: 360 } },
    }))
    const { result } = renderHook(() => useWindowLayout(noCanvas))
    act(() => {
      Object.defineProperty(window, 'innerWidth', { value: 500, configurable: true })
      window.dispatchEvent(new Event('resize'))
    })
    expect(result.current.layout.rects.services).toEqual({ x: 900, y: 500, w: 900, h: 360 })
    expect(result.current.canvas.w).toBe(500)
  })
})
