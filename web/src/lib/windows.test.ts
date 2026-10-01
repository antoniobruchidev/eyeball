import { afterEach, describe, expect, it } from 'vitest'
import {
  BASE_SIZE, EMPTY_LAYOUT, MIN_H, MIN_W, PANELS, TITLE_H, GRAB,
  clampRect, closePanel, contentScale, defaultRect, dragRect,
  focusPanel, openPanel, readLayout, setRect, writeLayout, zIndexOf,
} from './windows'

const B = { w: 1600, h: 900 }

afterEach(() => window.localStorage.clear())

describe('clampRect', () => {
  it('leaves a rect that fits alone', () => {
    const r = { x: 100, y: 100, w: 400, h: 300 }
    expect(clampRect(r, B)).toEqual(r)
  })

  it('enforces the minimum size', () => {
    expect(clampRect({ x: 0, y: 0, w: 10, h: 10 }, B)).toEqual({ x: 0, y: 0, w: MIN_W, h: MIN_H })
  })

  it('never makes a window bigger than the canvas', () => {
    const r = clampRect({ x: 0, y: 0, w: 5000, h: 5000 }, B)
    expect(r.w).toBe(B.w)
    expect(r.h).toBe(B.h)
  })

  it('keeps the title bar reachable from a bigger monitor', () => {
    const r = clampRect({ x: 3000, y: 2000, w: 400, h: 300 }, B)
    expect(r.x).toBe(B.w - GRAB)
    expect(r.y).toBe(B.h - TITLE_H)
  })

  it('keeps a sliver of a window dragged off the left edge', () => {
    const r = clampRect({ x: -1000, y: -50, w: 400, h: 300 }, B)
    expect(r.x).toBe(GRAB - 400)
    expect(r.y).toBe(0)
  })
})

describe('dragRect', () => {
  const start = { x: 100, y: 100, w: 400, h: 300 }

  it('moves without resizing', () => {
    expect(dragRect(start, 'move', 30, -20)).toEqual({ x: 130, y: 80, w: 400, h: 300 })
  })

  it('grows from the south-east corner', () => {
    expect(dragRect(start, 'se', 50, 40)).toEqual({ x: 100, y: 100, w: 450, h: 340 })
  })

  it('pulls the west edge without moving the east edge', () => {
    const r = dragRect(start, 'w', -50, 0)
    expect(r).toEqual({ x: 50, y: 100, w: 450, h: 300 })
    expect(r.x + r.w).toBe(start.x + start.w)
  })

  it('stops the north edge at the minimum height without sliding the window', () => {
    const r = dragRect(start, 'n', 0, 1000)
    expect(r.h).toBe(MIN_H)
    expect(r.y + r.h).toBe(start.y + start.h)
  })
})

describe('open / close / focus', () => {
  it('opens at the default rect and on top', () => {
    const l = openPanel(EMPTY_LAYOUT, 'services', B)
    expect(l.open).toEqual(['services'])
    expect(l.rects.services).toEqual(clampRect(defaultRect('services', B), B))
    expect(l.order[l.order.length - 1]).toBe('services')
  })

  it('opens the Preview beside the Queue, never over its verdict pane', () => {
    const queue = defaultRect('queue', B)
    const preview = defaultRect('preview', B)
    expect(preview.x).toBeGreaterThanOrEqual(queue.x + queue.w)
    expect(preview.x + preview.w).toBeLessThanOrEqual(B.w)
  })

  it('reopens where it was closed', () => {
    const moved = setRect(openPanel(EMPTY_LAYOUT, 'queue', B), 'queue', { x: 500, y: 200, w: 300, h: 400 })
    const back = openPanel(closePanel(moved, 'queue'), 'queue', B)
    expect(back.rects.queue).toEqual({ x: 500, y: 200, w: 300, h: 400 })
  })

  it('does not list a panel twice when opened twice', () => {
    const l = openPanel(openPanel(EMPTY_LAYOUT, 'queue', B), 'queue', B)
    expect(l.open).toEqual(['queue'])
  })

  it('stacks the focused window above the others', () => {
    let l = openPanel(EMPTY_LAYOUT, 'queue', B)
    l = openPanel(l, 'services', B)
    l = focusPanel(l, 'queue')
    expect(zIndexOf(l, 'queue')).toBeGreaterThan(zIndexOf(l, 'services'))
  })
})

describe('contentScale', () => {
  it('is 1 at the base size', () => {
    const { w, h } = BASE_SIZE.queue
    expect(contentScale({ x: 0, y: 0, w, h }, 'queue')).toBe(1)
  })

  it('grows with the window area', () => {
    const { w, h } = BASE_SIZE.services
    expect(contentScale({ x: 0, y: 0, w: w * 1.5, h: h * 1.5 }, 'services')).toBe(1.5)
  })

  it('is clamped at both ends', () => {
    expect(contentScale({ x: 0, y: 0, w: 5000, h: 5000 }, 'queue')).toBe(1.6)
    expect(contentScale({ x: 0, y: 0, w: MIN_W, h: MIN_H }, 'services')).toBe(0.85)
  })
})

describe('persistence', () => {
  it('starts with everything docked', () => {
    expect(readLayout()).toEqual(EMPTY_LAYOUT)
    expect(EMPTY_LAYOUT.open).toEqual([])
  })

  it('round-trips a layout', () => {
    const l = openPanel(EMPTY_LAYOUT, 'terminal', B)
    writeLayout(l)
    expect(readLayout()).toEqual(l)
  })

  it('drops unknown panels and garbage rects', () => {
    window.localStorage.setItem('eyeball.layout', JSON.stringify({
      open: ['queue', 'nope'],
      order: ['nope', 'queue'],
      rects: { queue: { x: 'a', y: 0, w: 1, h: 1 }, nope: { x: 0, y: 0, w: 1, h: 1 } },
    }))
    const l = readLayout()
    expect(l.open).toEqual(['queue'])
    expect([...l.order].sort()).toEqual([...PANELS].sort())
    expect(l.rects).toEqual({})
  })

  it('forgets the Verdict and Screening panels, which now live in the Queue', () => {
    window.localStorage.setItem('eyeball.layout', JSON.stringify({
      open: ['verdict', 'queue', 'screening'],
      order: [],
      rects: { verdict: { x: 0, y: 0, w: 640, h: 320 } },
    }))
    const l = readLayout()
    expect(l.open).toEqual(['queue'])
    expect(l.rects).toEqual({})
    expect(PANELS).toEqual(['queue', 'preview', 'services', 'terminal'])
  })

  it('sizes the Queue for its list and its pane', () => {
    expect(BASE_SIZE.queue).toEqual({ w: 840, h: 600 })
  })

  it('drops rects saved by an older layout version', () => {
    // Saved before the Queue gained its pane: a 360-wide Queue would leave
    // the verdict pane about 180px, and the old Preview spot covers it.
    window.localStorage.setItem('eyeball.layout', JSON.stringify({
      open: ['queue'], order: [],
      rects: { queue: { x: 16, y: 16, w: 360, h: 600 }, preview: { x: 392, y: 16, w: 900, h: 600 } },
    }))
    const l = readLayout()
    expect(l.open).toEqual(['queue'])
    expect(l.rects).toEqual({})
  })

  it('survives unparseable storage', () => {
    window.localStorage.setItem('eyeball.layout', '{not json')
    expect(readLayout()).toEqual(EMPTY_LAYOUT)
  })
})
