# Floating Windows Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the fixed-grid dashboard with a fixed header, an empty canvas, and a bottom dock of panels. Each panel opens as a draggable, resizable window whose text scales with its size.

**Architecture:** A pure layout model (`lib/windows.ts`) owns rects, open state, stacking order, clamping, drag math, scale and persistence, and is fully unit-tested. A hook (`lib/useWindowLayout.ts`) wraps it in React state. Two thin components consume it: `FloatingWindow` (title bar, edges, zoom) and `Dock` (chips and badges). `App.tsx` maps each panel id to the existing component that fills it. The terminal drawer becomes a `TerminalPanel` that fills its window.

**Tech Stack:** React 19, TypeScript, Vite, Vitest with jsdom and @testing-library/react. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-01-floating-windows-design.md`

## Global Constraints

- No new npm dependencies. Drag and resize use hand-rolled pointer events.
- Every localStorage read and write is wrapped in try/catch, and a failure falls back silently (see `readCollapsed` in `ServicesStrip.tsx` for the reason).
- Minimum window size is 240×140. The title bar is 32px tall, and at least 48px of a window stays inside the canvas horizontally.
- Content scale = `sqrt(area / base area)`, clamped to 0.85–1.6 and rounded to 2 decimals.
- Terminal font size = `Math.round(13 × scale)`.
- The preview window is never scaled.
- The queue badge counts pending tasks only. The preview badge counts pending tasks with previews.
- With no window showing, the canvas shows only the hint "Nothing open — pick a panel from the dock below." The header is the only fixed component.
- Phone layout is out of scope. Leave the terminal's existing phone key bar as it is, but add nothing new for phones.
- Layout storage key: `eyeball.layout`.
- Run frontend commands from `web/`: tests with `npx vitest run <path>`, lint with `npm run lint`, the full build with `npm run build`.

## Review Focus

1. **Stored layout from a bigger monitor or hand-edited garbage:** windows must load inside the canvas with the title bar reachable, and unknown panel ids or non-numeric rects must be dropped. Pinned in Task 1 (`readLayout`, `clampRect` tests).
2. **Pressing `f` or "adopt into fail note" while Verdict is docked:** the window must open and the note must get the focus or the text, rather than silently doing nothing. Pinned in Task 6 (`pendingNote` effect test via `noteIntent`).
3. **Dragging fast across the preview iframe:** the drag must not stall. Covered by the shield (Task 6) and an eyeball task (Task 7). jsdom cannot exercise it.
4. **Resizing the terminal window:** the pty must receive the new cols/rows, and the font must change without leaving an unfitted or blank grid. Covered by an eyeball task (Task 7). xterm cannot run in jsdom.
5. **Selecting a non-preview task while the Preview window is open:** the window hides, the chip is disabled, and the window comes back in the same place for the next preview task. Pinned in Task 6 (`visiblePanels` test).

## Before starting

The working tree has uncommitted work (services log tabs and header docs; eyeball tasks #15–17). Ask the user to commit or stash it before Task 1. Do not commit it yourself as part of this plan.

---

### Task 1: Pure layout model

**Files:**
- Create: `web/src/lib/windows.ts`
- Test: `web/src/lib/windows.test.ts`

**Interfaces:**
- Produces:
  - `type PanelId = 'queue' | 'preview' | 'verdict' | 'screening' | 'services' | 'terminal'`
  - `PANELS: PanelId[]`, `PANEL_TITLES: Record<PanelId, string>`, `BASE_SIZE: Record<PanelId, { w: number; h: number }>`
  - `interface Rect { x: number; y: number; w: number; h: number }`, `interface Bounds { w: number; h: number }`
  - `interface Layout { open: PanelId[]; order: PanelId[]; rects: Partial<Record<PanelId, Rect>> }`
  - `type Edge = 'move' | 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw'`, `EDGES: Edge[]` (the 8 resize edges, without `'move'`)
  - `MIN_W = 240`, `MIN_H = 140`, `TITLE_H = 32`, `GRAB = 48`, `EMPTY_LAYOUT: Layout`
  - `defaultRect(id: PanelId, bounds: Bounds): Rect`
  - `clampRect(r: Rect, b: Bounds): Rect`, `clampAll(l: Layout, b: Bounds): Layout`
  - `dragRect(start: Rect, edge: Edge, dx: number, dy: number): Rect`
  - `openPanel(l: Layout, id: PanelId, b: Bounds): Layout`, `closePanel(l: Layout, id: PanelId): Layout`, `focusPanel(l: Layout, id: PanelId): Layout`, `setRect(l: Layout, id: PanelId, r: Rect): Layout`
  - `zIndexOf(l: Layout, id: PanelId): number`
  - `contentScale(r: Rect, id: PanelId): number`
  - `readLayout(): Layout`, `writeLayout(l: Layout): void`

- [ ] **Step 1: Write the failing tests**

```ts
// web/src/lib/windows.test.ts
import { afterEach, describe, expect, it } from 'vitest'
import {
  BASE_SIZE, EMPTY_LAYOUT, MIN_H, MIN_W, PANELS, TITLE_H, GRAB,
  clampAll, clampRect, closePanel, contentScale, defaultRect, dragRect,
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
    const l = openPanel(EMPTY_LAYOUT, 'verdict', B)
    expect(l.open).toEqual(['verdict'])
    expect(l.rects.verdict).toEqual(clampRect(defaultRect('verdict', B), B))
    expect(l.order[l.order.length - 1]).toBe('verdict')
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

  it('clampAll pulls every stored rect back into a smaller canvas', () => {
    const l = setRect(EMPTY_LAYOUT, 'terminal', { x: 1500, y: 850, w: 900, h: 320 })
    const small = { w: 800, h: 600 }
    expect(clampAll(l, small).rects.terminal).toEqual(clampRect(l.rects.terminal!, small))
  })
})

describe('contentScale', () => {
  it('is 1 at the base size', () => {
    const { w, h } = BASE_SIZE.queue
    expect(contentScale({ x: 0, y: 0, w, h }, 'queue')).toBe(1)
  })

  it('grows with the window area', () => {
    const { w, h } = BASE_SIZE.verdict
    expect(contentScale({ x: 0, y: 0, w: w * 1.5, h: h * 1.5 }, 'verdict')).toBe(1.5)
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
    const l = openPanel(EMPTY_LAYOUT, 'screening', B)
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

  it('survives unparseable storage', () => {
    window.localStorage.setItem('eyeball.layout', '{not json')
    expect(readLayout()).toEqual(EMPTY_LAYOUT)
  })
})
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `npx vitest run src/lib/windows.test.ts`
Expected: FAIL with "Failed to resolve import './windows'".

- [ ] **Step 3: Implement**

```ts
// web/src/lib/windows.ts
/**
 * The dashboard's window layout as plain data: which panels are open, where,
 * how big, and which is on top. Everything here is pure except the two
 * storage functions at the bottom, so the geometry can be tested without a
 * DOM that knows how to drag.
 */

export type PanelId = 'queue' | 'preview' | 'verdict' | 'screening' | 'services' | 'terminal'

export const PANELS: PanelId[] = ['queue', 'preview', 'verdict', 'screening', 'services', 'terminal']

export const PANEL_TITLES: Record<PanelId, string> = {
  queue: 'Queue',
  preview: 'Preview',
  verdict: 'Verdict',
  screening: 'Screening',
  services: 'Services',
  terminal: 'Terminal',
}

/** The size at which a panel's content renders at scale 1. Fixed numbers
 * rather than a fraction of the viewport, so the same window size reads the
 * same on every monitor. */
export const BASE_SIZE: Record<PanelId, { w: number; h: number }> = {
  queue: { w: 360, h: 600 },
  preview: { w: 900, h: 600 },
  verdict: { w: 640, h: 320 },
  screening: { w: 420, h: 360 },
  services: { w: 900, h: 360 },
  terminal: { w: 900, h: 320 },
}

export interface Rect { x: number; y: number; w: number; h: number }
export interface Bounds { w: number; h: number }

export interface Layout {
  open: PanelId[]
  /** Back to front. Always holds every panel exactly once. */
  order: PanelId[]
  rects: Partial<Record<PanelId, Rect>>
}

export type Edge = 'move' | 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw'
export const EDGES: Edge[] = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']

export const MIN_W = 240
export const MIN_H = 140
export const TITLE_H = 32
/** How much of a window must stay inside the canvas horizontally, so it can
 * always be grabbed back. */
export const GRAB = 48

export const EMPTY_LAYOUT: Layout = { open: [], order: [...PANELS], rects: {} }

const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi)

export function defaultRect(id: PanelId, b: Bounds): Rect {
  const { w, h } = BASE_SIZE[id]
  const at = (x: number, y: number): Rect => ({ x, y, w, h })
  switch (id) {
    case 'queue': return at(16, 16)
    case 'preview': return at(392, 16)
    case 'verdict': return at(392, b.h - h - 16)
    case 'screening': return at(b.w - w - 16, 16)
    case 'services': return at(16, 16)
    case 'terminal': return at(16, b.h - h - 16)
  }
}

export function clampRect(r: Rect, b: Bounds): Rect {
  const w = clamp(r.w, MIN_W, Math.max(MIN_W, b.w))
  const h = clamp(r.h, MIN_H, Math.max(MIN_H, b.h))
  return {
    x: clamp(r.x, GRAB - w, b.w - GRAB),
    y: clamp(r.y, 0, Math.max(0, b.h - TITLE_H)),
    w,
    h,
  }
}

export function clampAll(l: Layout, b: Bounds): Layout {
  const rects: Layout['rects'] = {}
  for (const id of PANELS) {
    const r = l.rects[id]
    if (r) rects[id] = clampRect(r, b)
  }
  return { ...l, rects }
}

/** The rect after dragging `edge` by (dx, dy) from `start`. A west or north
 * edge that hits the minimum stops there instead of pushing the window. */
export function dragRect(start: Rect, edge: Edge, dx: number, dy: number): Rect {
  if (edge === 'move') return { ...start, x: start.x + dx, y: start.y + dy }
  let { x, y, w, h } = start
  if (edge.includes('e')) w = Math.max(MIN_W, start.w + dx)
  if (edge.includes('w')) {
    w = Math.max(MIN_W, start.w - dx)
    x = start.x + start.w - w
  }
  if (edge.includes('s')) h = Math.max(MIN_H, start.h + dy)
  if (edge.includes('n')) {
    h = Math.max(MIN_H, start.h - dy)
    y = start.y + start.h - h
  }
  return { x, y, w, h }
}

export function focusPanel(l: Layout, id: PanelId): Layout {
  if (l.order[l.order.length - 1] === id) return l
  return { ...l, order: [...l.order.filter(p => p !== id), id] }
}

export function setRect(l: Layout, id: PanelId, r: Rect): Layout {
  return { ...l, rects: { ...l.rects, [id]: r } }
}

export function openPanel(l: Layout, id: PanelId, b: Bounds): Layout {
  const rect = clampRect(l.rects[id] ?? defaultRect(id, b), b)
  const open = l.open.includes(id) ? l.open : [...l.open, id]
  return focusPanel({ ...setRect(l, id, rect), open }, id)
}

export function closePanel(l: Layout, id: PanelId): Layout {
  return { ...l, open: l.open.filter(p => p !== id) }
}

/** Relative to the canvas, which isolates its own stacking context — so
 * these never compete with the modal or the flash toast. */
export function zIndexOf(l: Layout, id: PanelId): number {
  return 1 + l.order.indexOf(id)
}

export function contentScale(r: Rect, id: PanelId): number {
  const base = BASE_SIZE[id]
  const s = Math.sqrt((r.w * r.h) / (base.w * base.h))
  return Math.round(clamp(s, 0.85, 1.6) * 100) / 100
}

const KEY = 'eyeball.layout'

const isPanel = (v: unknown): v is PanelId => PANELS.includes(v as PanelId)

function isRect(v: unknown): v is Rect {
  if (typeof v !== 'object' || v === null) return false
  const r = v as Record<string, unknown>
  return ['x', 'y', 'w', 'h'].every(k => typeof r[k] === 'number' && Number.isFinite(r[k]))
}

// Same reasoning as ServicesStrip's readCollapsed: storage can throw, and
// this runs in a useState initialiser with no error boundary above it.
export function readLayout(): Layout {
  try {
    const raw = window.localStorage.getItem(KEY)
    if (!raw) return EMPTY_LAYOUT
    const parsed = JSON.parse(raw) as Partial<Record<keyof Layout, unknown>>
    const open = Array.isArray(parsed.open) ? parsed.open.filter(isPanel) : []
    const stored = Array.isArray(parsed.order) ? parsed.order.filter(isPanel) : []
    const order = [...new Set(stored), ...PANELS.filter(p => !stored.includes(p))]
    const rects: Layout['rects'] = {}
    const rawRects = (parsed.rects ?? {}) as Record<string, unknown>
    for (const id of PANELS) {
      if (isRect(rawRects[id])) rects[id] = rawRects[id] as Rect
    }
    return { open: [...new Set(open)], order, rects }
  } catch {
    return EMPTY_LAYOUT
  }
}

export function writeLayout(l: Layout) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(l))
  } catch {
    // The layout just doesn't survive a reload this session.
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `npx vitest run src/lib/windows.test.ts`
Expected: PASS, all tests.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/windows.ts web/src/lib/windows.test.ts
git commit -m "feat(web): pure window layout model for the floating dashboard"
```

---

### Task 2: Dock badge counts

**Files:**
- Modify: `web/src/lib/queue.ts` (add after `hasPreview`)
- Test: `web/src/lib/queue.test.ts`

**Interfaces:**
- Consumes: `hasPreview(task: Task): boolean` (existing)
- Produces: `dockBadges(tasks: Task[]): { queue: number; preview: number }`

- [ ] **Step 1: Write the failing test** (append to `queue.test.ts`, and add `dockBadges` to its import from `./queue`; `mk` and `withPreviews` already exist in that file)

```ts
describe('dockBadges', () => {
  it('counts only pending tasks, and pending previews separately', () => {
    const tasks = [
      withPreviews(1, [1]),
      mk(2),
      { ...withPreviews(3, [1]), status: 'failed' as const },
      { ...withPreviews(4, [1]), status: 'passed' as const },
    ]
    expect(dockBadges(tasks)).toEqual({ queue: 2, preview: 1 })
  })

  it('is zero for an empty queue', () => {
    expect(dockBadges([])).toEqual({ queue: 0, preview: 0 })
  })
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/lib/queue.test.ts`
Expected: FAIL, "dockBadges is not a function" (or an import error).

- [ ] **Step 3: Implement** (in `queue.ts`, directly after `hasPreview`)

```ts
/** Counts for the dock chips. Pending only: a failed task is waiting on the
 * agent, not on the human, so it is not on their to-do. */
export function dockBadges(tasks: Task[]): { queue: number; preview: number } {
  const pending = tasks.filter(t => t.status === 'pending')
  return { queue: pending.length, preview: pending.filter(hasPreview).length }
}
```

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/lib/queue.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/queue.ts web/src/lib/queue.test.ts
git commit -m "feat(web): dock badge counts for pending tasks and previews"
```

---

### Task 3: FloatingWindow and Dock components

**Files:**
- Create: `web/src/components/FloatingWindow.tsx`, `web/src/components/Dock.tsx`
- Test: `web/src/components/FloatingWindow.test.tsx`, `web/src/components/Dock.test.tsx`

**Interfaces:**
- Consumes: `Rect`, `Bounds`, `Edge`, `EDGES`, `PanelId`, `clampRect`, `dragRect` from `../lib/windows`
- Produces:
  - `FloatingWindow(props: { title: string; rect: Rect; z: number; zoom?: number; bounds: () => Bounds; onFocus: () => void; onClose: () => void; onRect: (r: Rect) => void; onGesture: (active: boolean) => void; children: ReactNode })`
  - `interface DockItem { id: PanelId; title: string; badge?: number; disabled?: boolean; hint?: string }`
  - `Dock(props: { items: DockItem[]; open: PanelId[]; onActivate: (id: PanelId) => void })`

- [ ] **Step 1: Write the failing tests**

```tsx
// web/src/components/FloatingWindow.test.tsx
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
    fireEvent.pointerMove(window, { clientX: 40, clientY: -500 })
    expect(p.onRect).toHaveBeenLastCalledWith({ x: 130, y: 0, w: 400, h: 300 })
    fireEvent.pointerUp(window)
    expect(p.onGesture).toHaveBeenLastCalledWith(false)
  })
})
```

```tsx
// web/src/components/Dock.test.tsx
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

  it('marks open panels and activates on click', () => {
    const onActivate = vi.fn()
    render(<Dock items={[{ id: 'verdict', title: 'Verdict' }]} open={['verdict']} onActivate={onActivate} />)
    const chip = screen.getByRole('button', { name: 'Verdict' })
    expect(chip.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(chip)
    expect(onActivate).toHaveBeenCalledWith('verdict')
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `npx vitest run src/components/FloatingWindow.test.tsx src/components/Dock.test.tsx`
Expected: FAIL with import-resolution errors.

- [ ] **Step 3: Implement**

```tsx
// web/src/components/FloatingWindow.tsx
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { EDGES, clampRect, dragRect } from '../lib/windows'
import type { Bounds, Edge, Rect } from '../lib/windows'

interface Props {
  title: string
  rect: Rect
  z: number
  /** CSS zoom for the content. Omitted for content that must not be
   * scaled: the page under review, and xterm, which measures its own cells. */
  zoom?: number
  bounds: () => Bounds
  onFocus: () => void
  onClose: () => void
  onRect: (r: Rect) => void
  /** True from pointerdown to pointerup of a drag or resize. App uses it to
   * raise the shield that stops the preview iframe eating pointer events. */
  onGesture: (active: boolean) => void
  children: ReactNode
}

export function FloatingWindow({
  title, rect, z, zoom, bounds, onFocus, onClose, onRect, onGesture, children,
}: Props) {
  const start = (edge: Edge, event: ReactPointerEvent) => {
    if (event.button !== 0) return
    event.preventDefault()
    const sx = event.clientX
    const sy = event.clientY
    const from = rect
    onGesture(true)
    const move = (moved: PointerEvent) => {
      onRect(clampRect(dragRect(from, edge, moved.clientX - sx, moved.clientY - sy), bounds()))
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      onGesture(false)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  return (
    <section
      className="window"
      aria-label={title}
      style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h, zIndex: z }}
      onPointerDownCapture={onFocus}
    >
      <header className="window-bar" onPointerDown={e => start('move', e)}>
        <span className="window-title">{title}</span>
        <button
          className="window-close"
          aria-label={`Collapse ${title}`}
          onPointerDown={e => e.stopPropagation()}
          onClick={onClose}
        >–</button>
      </header>
      <div className="window-body">
        <div className="window-content" style={zoom === undefined ? undefined : { zoom }}>
          {children}
        </div>
      </div>
      {EDGES.map(edge => (
        <div
          key={edge}
          className={`window-edge window-edge--${edge}`}
          onPointerDown={e => start(edge, e)}
        />
      ))}
    </section>
  )
}
```

```tsx
// web/src/components/Dock.tsx
import type { PanelId } from '../lib/windows'

export interface DockItem {
  id: PanelId
  title: string
  badge?: number
  disabled?: boolean
  /** Shown as the tooltip, and the only explanation a disabled chip gets. */
  hint?: string
}

interface Props {
  items: DockItem[]
  open: PanelId[]
  /** Opens a docked panel, or brings an open one to the front. Collapsing
   * is the window's own button, so a chip click never hides anything. */
  onActivate: (id: PanelId) => void
}

export function Dock({ items, open, onActivate }: Props) {
  return (
    <nav className="dock" aria-label="Panels">
      {items.map(item => {
        const isOpen = open.includes(item.id)
        return (
          <button
            key={item.id}
            className={'dock-chip' + (isOpen ? ' dock-chip--open' : '')}
            aria-pressed={isOpen}
            disabled={item.disabled}
            title={item.hint}
            onClick={() => onActivate(item.id)}
          >
            {item.title}
            {item.badge ? <span className="dock-badge">{item.badge}</span> : null}
          </button>
        )
      })}
    </nav>
  )
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `npx vitest run src/components/FloatingWindow.test.tsx src/components/Dock.test.tsx`
Expected: PASS. jsdom here has `PointerEvent` (checked on 2026-10-01), so `clientX` carries through `fireEvent.pointerDown`.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/FloatingWindow.tsx web/src/components/FloatingWindow.test.tsx web/src/components/Dock.tsx web/src/components/Dock.test.tsx
git commit -m "feat(web): FloatingWindow and Dock components"
```

---

### Task 4: Services strip loses its own collapse

**Files:**
- Modify: `web/src/components/ServicesStrip.tsx` (lines 10, 15–38, 57, ~136–141, 205–226)
- Test: `web/src/components/ServicesStrip.test.tsx`

**Interfaces:**
- Produces: `ServicesStrip` with the same props. It always renders its body, because the dock now does the collapsing.

- [ ] **Step 1: Write the failing test** (append inside the existing `describe('ServicesStrip', …)`; `service` and `markup` already exist in that file)

```tsx
it('has no hide toggle of its own — the dock collapses it now', () => {
  window.localStorage.setItem('eyeball.services.open', 'closed')
  const html = markup(service({ name: 'web' }))
  expect(html).not.toContain('Hide services')
  expect(html).toContain('service-row')
  window.localStorage.clear()
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/components/ServicesStrip.test.tsx`
Expected: FAIL. The stored `closed` value hides the body, so there is no `service-row`.

- [ ] **Step 3: Implement.** In `ServicesStrip.tsx`:
  - Delete `const COLLAPSE_KEY = 'eyeball.services.open'`, the comment block above `readCollapsed`, and both `readCollapsed` and `writeCollapsed`.
  - Delete `const [open, setOpen] = useState(readCollapsed)` and the effect that calls `writeCollapsed(open)`.
  - In the JSX, delete the `<button className="link-button" onClick={() => setOpen(v => !v)}>…</button>` inside `.services-head`, and keep the `failure` span.
  - Delete the `{/* Not gated on \`open\` … */}` comment, which no longer describes anything.
  - Change `{open && !error && services.length === 0 && (` to `{!error && services.length === 0 && (`, and `{open && !error && services.length > 0 && (` to `{!error && services.length > 0 && (`.
  - Any existing tests that click "Hide services" or `Services (N)` now fail. Delete them, because the behaviour they covered is gone.

- [ ] **Step 4: Run to verify**

Run: `npx vitest run src/components/ServicesStrip.test.tsx && npm run lint`
Expected: PASS, and no lint errors (in particular, no unused `useState` import if it became unused).

- [ ] **Step 5: Commit**

```bash
git add web/src/components/ServicesStrip.tsx web/src/components/ServicesStrip.test.tsx
git commit -m "refactor(web): services strip drops its own collapse; the dock owns it"
```

---

### Task 5: TerminalDrawer becomes TerminalPanel

**Files:**
- Rename: `web/src/components/TerminalDrawer.tsx` → `web/src/components/TerminalPanel.tsx` (`git mv`)
- Modify: `web/src/styles.css` (terminal block, ~lines 350–390)
- Modify: `README.md` ("The terminal" section, ~lines 376–447)

**Interfaces:**
- Produces: `TerminalPanel({ fontSize }: { fontSize: number })`. It mounts only while its window is open. Unmounting closes the socket, and the sessions keep running server-side, the same as closing the drawer did.

xterm cannot run in jsdom, and this file has no component test today. Verification is `npm run build`, the existing `src/lib/terminal.test.ts`, and an eyeball task in Task 7.

- [ ] **Step 1: `git mv web/src/components/TerminalDrawer.tsx web/src/components/TerminalPanel.tsx`**

- [ ] **Step 2: Remove the drawer's own chrome.** In `TerminalPanel.tsx`:
  - Delete `HEIGHT_KEY`, `DEFAULT_HEIGHT`, `MIN_HEIGHT`, `MAX_HEIGHT_RATIO`, `readHeight`, `writeHeight` and their comments.
  - Change the signature to `export function TerminalPanel({ fontSize }: { fontSize: number })`.
  - Delete the `open`, `peek`, `height` and `offset` state and `peekRef`, together with the effect that syncs `peekRef`.
  - Delete `peekOffset` from the `../lib/terminal` import. Leave the function and its tests in `lib/terminal.ts`; removing them is a separate cleanup.
  - In `attach`'s `socket.onopen`, delete the `if (peekRef.current) return` line and the comment above it.
  - In the xterm mount effect: change the guard to `if (!hostRef.current || termRef.current) return`, change the deps from `[open]` to `[]`, replace `fontSize: 13` with `fontSize`, and delete the whole `term.onCursorMove(...)` block. Add `// eslint-disable-next-line react-hooks/exhaustive-deps` only if lint asks for it: fontSize is applied live by the effect below, so the mount must not depend on it.
  - In the session-list effect: delete `if (!open) return` and change the deps from `[open]` to `[]`.
  - Change the attach effect to `useEffect(() => { if (activeId) attach(activeId).catch(() => setError('could not attach')) }, [activeId, attach])`.
  - Delete `startDrag`, the `if (!enabled) return null` line, the whole `if (!open) { return (<button className="terminal-open" …) }` block, and the `bodyHeight` constant.

- [ ] **Step 3: Replace the window-resize fit effect** (the one with `[open, peek, height]` deps) with a size-and-font effect:

```tsx
  // The window, not the browser, decides the terminal's size now: a
  // ResizeObserver on the host sees both a window resize and a browser
  // resize. The font change from scaling the window lands in the same fit,
  // so the pty is told the final cols/rows once rather than twice.
  useEffect(() => {
    const host = hostRef.current
    const term = termRef.current
    if (!host || !term) return
    const send = debounce((cols: number, rows: number) => {
      sendIfOpen(socketRef.current, encodeResize(cols, rows))
    }, 100)
    const refit = () => {
      fitRef.current?.fit()
      send(term.cols, term.rows)
    }
    term.options.fontSize = fontSize
    refit()
    const observer = new ResizeObserver(refit)
    observer.observe(host)
    return () => {
      observer.disconnect()
      // Same as before: a pending debounce must not fire against a socket
      // that unmounting has already closed.
      send.cancel()
    }
  }, [fontSize])
```

  This effect must be declared **after** the xterm mount effect, because effects run in order and it reads `termRef.current`.

- [ ] **Step 4: Replace the returned JSX's outer element.** `<section className="terminal-drawer" style={{ height: bodyHeight }}>` becomes `<section className="terminal-panel">`. Delete `<div className="terminal-grip" … />`. In `.terminal-bar`, delete the peek `▴/▾` button and the `×` close button; the window's collapse button replaces both. Change `<div className="terminal-clip" data-peek=…>` to `<div className="terminal-clip">`, and `<div className="terminal-host" ref={hostRef} style={…} />` to `<div className="terminal-host" ref={hostRef} />`. Keep the tabs, `+`, error, evicted and phone key bar unchanged.

- [ ] **Step 5: CSS.** In `styles.css`, delete `.terminal-open`, `.terminal-drawer`, `.terminal-grip`, `.terminal-grip:hover`, both `.terminal-clip[data-peek="yes"]` rules and the `:root { --terminal-row: 20px; }` line. Add:

```css
.terminal-panel { flex: 1; min-height: 0; display: flex; flex-direction: column;
  background: #12141a; }
```

  Keep `.terminal-clip { flex: 1; overflow: hidden; padding: 0 8px 8px; }` and `.terminal-host { height: 100%; }`.

- [ ] **Step 6: README.** In "The terminal":
  - Change "puts a shell in a drawer at the bottom of the" to "puts a shell in a Terminal window, opened from the dock at the bottom of the". Re-read the sentence and fix the words that follow so it still reads.
  - Replace each later "the drawer" with "the terminal window".
  - Delete the paragraph that starts "The collapse button shrinks the drawer to a single row", and replace it with: "Collapsing the window to the dock disconnects this viewer only; sessions keep running and reattach when you open it again. Making the window bigger also makes the text bigger, and the session is told its new size."
  - On line ~54 of the command table, change "plus a shell drawer in the dashboard" to "plus a terminal window in the dashboard".

- [ ] **Step 7: Verify**

Run: `npx vitest run src/lib/terminal.test.ts && npm run lint`
Expected: PASS. `npm run build` still fails at this point because `App.tsx` imports `TerminalDrawer`, and Task 6 fixes that. Do not commit a broken build: go straight on to Task 6 and commit both together at the end of Task 6.

---

### Task 6: Wire the workspace into App

**Files:**
- Create: `web/src/lib/useWindowLayout.ts`
- Create: `web/src/lib/workspace.ts`, `web/src/lib/workspace.test.ts`
- Modify: `web/src/App.tsx`
- Modify: `web/src/styles.css`

**Interfaces:**
- Consumes: everything from Task 1; `dockBadges` (Task 2); `FloatingWindow`, `Dock`, `DockItem` (Task 3); `TerminalPanel` (Task 5)
- Produces:
  - `useWindowLayout(canvasRef: RefObject<HTMLElement | null>): { layout: Layout; bounds: () => Bounds; open: (id: PanelId) => void; close: (id: PanelId) => void; focus: (id: PanelId) => void; move: (id: PanelId, r: Rect) => void; gesture: boolean; setGesture: (active: boolean) => void }`
  - `visiblePanels(open: PanelId[], ctx: { hasPreview: boolean; terminal: boolean }): PanelId[]`
  - `type NoteIntent = { kind: 'focus' } | { kind: 'adopt'; text: string }`
  - `applyNoteIntent(intent: NoteIntent, target: { focus: () => void; adopt: (text: string) => void }): void`

- [ ] **Step 1: Write the failing tests**

```ts
// web/src/lib/workspace.test.ts
import { describe, expect, it, vi } from 'vitest'
import { applyNoteIntent, visiblePanels } from './workspace'

describe('visiblePanels', () => {
  it('hides an open preview while the task has none, and keeps it open', () => {
    const open = ['queue', 'preview'] as const
    expect(visiblePanels([...open], { hasPreview: false, terminal: true })).toEqual(['queue'])
    expect(visiblePanels([...open], { hasPreview: true, terminal: true })).toEqual(['queue', 'preview'])
  })

  it('never shows the terminal when the server has it off', () => {
    expect(visiblePanels(['terminal', 'services'], { hasPreview: false, terminal: false }))
      .toEqual(['services'])
  })
})

describe('applyNoteIntent', () => {
  it('focuses the note for f', () => {
    const target = { focus: vi.fn(), adopt: vi.fn() }
    applyNoteIntent({ kind: 'focus' }, target)
    expect(target.focus).toHaveBeenCalledOnce()
    expect(target.adopt).not.toHaveBeenCalled()
  })

  it('adopts a screening finding', () => {
    const target = { focus: vi.fn(), adopt: vi.fn() }
    applyNoteIntent({ kind: 'adopt', text: 'badge overlaps' }, target)
    expect(target.adopt).toHaveBeenCalledWith('badge overlaps')
  })
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/lib/workspace.test.ts`
Expected: FAIL with an import-resolution error.

- [ ] **Step 3: Implement the two lib files**

```ts
// web/src/lib/workspace.ts
import type { PanelId } from './windows'

/** Which open panels actually render. An open Preview stays open in the
 * layout while a non-preview task is selected, so it comes back in the same
 * place for the next preview task instead of re-opening at its default. */
export function visiblePanels(
  open: PanelId[],
  ctx: { hasPreview: boolean; terminal: boolean },
): PanelId[] {
  return open.filter(id =>
    (id !== 'preview' || ctx.hasPreview) && (id !== 'terminal' || ctx.terminal))
}

/** Something the human asked the note to do while the Verdict window may
 * still be docked. It is held until the window has mounted, because before
 * that there is no note to focus and no panel to adopt into. */
export type NoteIntent = { kind: 'focus' } | { kind: 'adopt'; text: string }

export function applyNoteIntent(
  intent: NoteIntent,
  target: { focus: () => void; adopt: (text: string) => void },
) {
  if (intent.kind === 'focus') target.focus()
  else target.adopt(intent.text)
}
```

```ts
// web/src/lib/useWindowLayout.ts
import { useCallback, useEffect, useState } from 'react'
import type { RefObject } from 'react'
import {
  clampAll, closePanel, focusPanel, openPanel, readLayout, setRect, writeLayout,
} from './windows'
import type { Bounds, Layout, PanelId, Rect } from './windows'

export function useWindowLayout(canvasRef: RefObject<HTMLElement | null>) {
  const [layout, setLayout] = useState<Layout>(readLayout)
  const [gesture, setGesture] = useState(false)

  const bounds = useCallback((): Bounds => {
    const el = canvasRef.current
    return el
      ? { w: el.clientWidth, h: el.clientHeight }
      : { w: window.innerWidth, h: window.innerHeight }
  }, [canvasRef])

  // Written from an effect, never from inside an updater (see the
  // `advancing` comment in App.tsx for why updaters must stay pure), and
  // held back mid-drag so a resize is one write rather than one per frame.
  useEffect(() => {
    if (!gesture) writeLayout(layout)
  }, [layout, gesture])

  // A stored layout from a bigger screen, or a browser window made smaller,
  // must never leave a title bar out of reach.
  useEffect(() => {
    const onResize = () => setLayout(l => clampAll(l, bounds()))
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [bounds])

  const open = useCallback((id: PanelId) => setLayout(l => openPanel(l, id, bounds())), [bounds])
  const close = useCallback((id: PanelId) => setLayout(l => closePanel(l, id)), [])
  const focus = useCallback((id: PanelId) => setLayout(l => focusPanel(l, id)), [])
  const move = useCallback((id: PanelId, r: Rect) => setLayout(l => setRect(l, id, r)), [])

  return { layout, bounds, open, close, focus, move, gesture, setGesture }
}
```

- [ ] **Step 4: Run to verify**

Run: `npx vitest run src/lib/workspace.test.ts`
Expected: PASS.

- [ ] **Step 5: Rewire `App.tsx`.**

Imports: replace `import { TerminalDrawer } from './components/TerminalDrawer'` with the lines below, and add `dockBadges` to the `./lib/queue` import:

```tsx
import { Dock } from './components/Dock'
import type { DockItem } from './components/Dock'
import { FloatingWindow } from './components/FloatingWindow'
import { TerminalPanel } from './components/TerminalPanel'
import { useWindowLayout } from './lib/useWindowLayout'
import { PANEL_TITLES, contentScale, zIndexOf } from './lib/windows'
import type { PanelId } from './lib/windows'
import { applyNoteIntent, visiblePanels } from './lib/workspace'
import type { NoteIntent } from './lib/workspace'
```

Add after `const verdictPanelRef = …`:

```tsx
  const canvasRef = useRef<HTMLDivElement>(null)
  const windows = useWindowLayout(canvasRef)
  const openWindow = windows.open
  const verdictOpen = windows.layout.open.includes('verdict')

  // `f` and "adopt" both act on the note, which does not exist while the
  // Verdict window is docked. Open it, then act once it has mounted —
  // this effect runs after the commit that mounts it, so the refs are set.
  const [noteIntent, setNoteIntent] = useState<NoteIntent | null>(null)
  useEffect(() => {
    if (!noteIntent || !verdictOpen) return
    applyNoteIntent(noteIntent, {
      focus: () => noteRef.current?.focus(),
      adopt: text => verdictPanelRef.current?.adoptNote(text),
    })
    setNoteIntent(null)
  }, [noteIntent, verdictOpen])
```

Replace the existing `adoptNote` callback with:

```tsx
  const adoptNote = useCallback((text: string) => {
    openWindow('verdict')
    setNoteIntent({ kind: 'adopt', text })
  }, [openWindow])
```

In the keydown handler:
- Change the `j` branch body to `setSelectedId(order[index + 1]); openWindow('queue')`.
- Change the `k` branch body to `setSelectedId(order[index - 1]); openWindow('queue')`.
- Change the `f` branch body to `event.preventDefault(); openWindow('verdict'); setNoteIntent({ kind: 'focus' })`.
- Add `openWindow` to the effect's deps.

Before the `return`, add:

```tsx
  const badges = dockBadges(tasks)
  const selectedHasPreview = selected !== null && hasPreview(selected)
  const terminalOn = config?.terminal === true
  const shown = visiblePanels(windows.layout.open, {
    hasPreview: selectedHasPreview, terminal: terminalOn,
  })

  const dockItems: DockItem[] = [
    { id: 'queue' as const, badge: badges.queue },
    {
      id: 'preview' as const, badge: badges.preview, disabled: !selectedHasPreview,
      hint: selectedHasPreview ? undefined : 'The selected task has no preview',
    },
    { id: 'verdict' as const },
    { id: 'screening' as const },
    { id: 'services' as const },
    ...(terminalOn ? [{ id: 'terminal' as const }] : []),
  ].map(item => ({ title: PANEL_TITLES[item.id], ...item }))

  const nothingToEyeball = (
    <p className="window-empty">
      Nothing to eyeball.{' '}
      {pending.length === 0 && counts.failed > 0
        ? `${counts.failed} awaiting a fix from the agent.`
        : 'Queue is clear.'}
    </p>
  )

  function panelContent(id: PanelId, scale: number) {
    switch (id) {
      case 'queue':
        return (
          <QueueRail
            tasks={tasks} counts={counts} selectedId={selectedId}
            onSelect={setSelectedId} screener={screener} onScreen={handleScreen}
          />
        )
      case 'preview':
        return selected && config && (
          <PreviewPane
            src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
            task={selected}
            selectedVersion={displayedVersion}
            onSelectVersion={setSelectedVersion}
          />
        )
      case 'verdict':
        return selected && config ? (
          <>
            {!hasPreview(selected) && (
              <TaskPane
                src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
                task={selected}
              />
            )}
            <VerdictPanel
              ref={verdictPanelRef} task={selected} onVerdict={handleVerdict}
              onArchive={handleArchive} noteRef={noteRef}
            />
          </>
        ) : nothingToEyeball
      case 'screening':
        return selected && selected.screenings.length > 0
          ? <ScreeningReport task={selected} onAdopt={adoptNote} />
          : <p className="window-empty">No screening report for this task.</p>
      case 'services':
        return <ServicesStrip services={services} error={servicesError} onChanged={refreshServices} />
      case 'terminal':
        return <TerminalPanel fontSize={Math.round(13 * scale)} />
    }
  }

  // The page under review and xterm are never zoomed; see FloatingWindow.
  const zooms = (id: PanelId) => id !== 'preview' && id !== 'terminal'
```

Replace the whole returned JSX from `<ServicesStrip` down to `<TerminalDrawer … />` (the header stays as it is) with:

```tsx
      <div className="canvas" ref={canvasRef}>
        {shown.length === 0 && (
          <p className="canvas-hint">Nothing open — pick a panel from the dock below.</p>
        )}
        {shown.map(id => {
          const rect = windows.layout.rects[id]
          if (!rect) return null
          const scale = contentScale(rect, id)
          return (
            <FloatingWindow
              key={id}
              title={PANEL_TITLES[id]}
              rect={rect}
              z={zIndexOf(windows.layout, id)}
              zoom={zooms(id) ? scale : undefined}
              bounds={windows.bounds}
              onFocus={() => windows.focus(id)}
              onClose={() => windows.close(id)}
              onRect={r => windows.move(id, r)}
              onGesture={windows.setGesture}
            >
              {panelContent(id, scale)}
            </FloatingWindow>
          )
        })}
      </div>

      <Dock items={dockItems} open={windows.layout.open} onActivate={openWindow} />

      {windows.gesture && <div className="drag-shield" />}
```

`openWindow` both opens a docked panel and brings an open one to the front, because `openPanel` ends with `focusPanel`.

- [ ] **Step 6: CSS.** In `styles.css`:
  - Replace `.app { display: grid; … height: 100vh; }` with `.app { display: flex; flex-direction: column; height: 100vh; }`.
  - In `.header`, delete `grid-column: 1 / -1; grid-row: 1;`.
  - Delete the comment block that starts "Pinned to the last row explicitly", because the grid it guarded is gone.
  - In `.rail`, delete `grid-row: 3;` and `border-right: 1px solid var(--line);`.
  - Delete the `.stage { … }` and `.stage-empty { … }` rules.
  - In `.services`, delete `grid-column: 1 / -1; grid-row: 2; border-bottom: 1px solid var(--line);` and `max-height: 42vh; overflow-y: auto;`, because the window scrolls now.
  - Append:

```css
/* The workspace: a canvas the windows float on, and the dock under it.
   `isolation` keeps the windows' z-indexes inside the canvas, so a window
   brought to the front can never cover the env modal or the flash toast. */
.canvas { position: relative; flex: 1; min-height: 0; overflow: hidden;
  isolation: isolate; }
.canvas-hint { position: absolute; inset: 0; display: flex; align-items: center;
  justify-content: center; margin: 0; color: var(--muted); }

.window { position: absolute; display: flex; flex-direction: column;
  background: var(--bg); border: 1px solid var(--line); border-radius: 6px;
  box-shadow: 0 8px 28px #0008; }
.window-bar { flex: none; height: 32px; display: flex; align-items: center;
  gap: 8px; padding: 0 6px 0 12px; background: var(--bg-rail);
  border-bottom: 1px solid var(--line); border-radius: 6px 6px 0 0;
  cursor: move; user-select: none; touch-action: none; }
.window-title { flex: 1; font-size: 12px; color: var(--muted);
  text-transform: uppercase; letter-spacing: .06em; }
.window-close { background: none; border: 0; color: var(--muted); font: inherit;
  font-size: 16px; line-height: 1; padding: 2px 8px; cursor: pointer; }
.window-close:hover { color: var(--text); }
.window-body { flex: 1; min-height: 0; overflow: auto; display: flex;
  flex-direction: column; border-radius: 0 0 6px 6px; }
.window-content { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.window-empty { color: var(--muted); padding: 16px 20px; margin: 0; }

.window-edge { position: absolute; touch-action: none; }
.window-edge--n, .window-edge--s { left: 8px; right: 8px; height: 6px; cursor: ns-resize; }
.window-edge--e, .window-edge--w { top: 8px; bottom: 8px; width: 6px; cursor: ew-resize; }
.window-edge--n { top: -3px; } .window-edge--s { bottom: -3px; }
.window-edge--e { right: -3px; } .window-edge--w { left: -3px; }
.window-edge--ne, .window-edge--nw, .window-edge--se, .window-edge--sw { width: 12px; height: 12px; }
.window-edge--ne { top: -3px; right: -3px; cursor: nesw-resize; }
.window-edge--sw { bottom: -3px; left: -3px; cursor: nesw-resize; }
.window-edge--nw { top: -3px; left: -3px; cursor: nwse-resize; }
.window-edge--se { bottom: -3px; right: -3px; cursor: nwse-resize; }

.dock { flex: none; display: flex; gap: 6px; padding: 6px 12px;
  border-top: 1px solid var(--line); background: var(--bg-rail); }
.dock-chip { display: flex; align-items: center; gap: 6px; background: none;
  border: 1px solid var(--line); border-radius: 4px; color: var(--muted);
  font: inherit; font-size: 13px; padding: 3px 10px; cursor: pointer; }
.dock-chip:hover:not(:disabled) { color: var(--text); border-color: var(--muted); }
.dock-chip--open { color: var(--text); border-color: var(--accent); }
.dock-chip:disabled { opacity: .45; cursor: default; }
.dock-badge { background: var(--accent); color: var(--bg); border-radius: 999px;
  font-size: 11px; font-weight: 600; min-width: 18px; padding: 0 5px;
  text-align: center; font-variant-numeric: tabular-nums; }

/* Raised for the length of a drag or resize. Without it, the pointer
   crossing the preview iframe hands every event to that other document
   and the window stops following. */
.drag-shield { position: fixed; inset: 0; z-index: 40; cursor: grabbing; }
```

  `.window` deliberately has no `overflow: hidden`. The resize edges stick out 3px past its border and would be clipped otherwise; the bar and the body round their own corners instead.

- [ ] **Step 7: Verify everything**

Run: `npm test && npm run lint && npm run build`
Expected: every suite passes, no lint errors, and the build succeeds. If `tsc` complains that `panelContent` can return `false` (from `selected && config && …`), wrap that case as `selected && config ? <PreviewPane … /> : null`.

- [ ] **Step 8: Commit** (includes Task 5's files)

```bash
git add -A web/src README.md
git commit -m "feat(web): floating-window workspace with dock, replacing the fixed grid"
```

---

### Task 7: Human verification and memory

**Files:**
- Modify: `/home/carpez/.claude/projects/-media-dev-eyeball-tracker/memory/floating-windows-followup.md`

- [ ] **Step 1: Run the app** (use the `run` skill) and confirm the dashboard loads with only the header, the hint and the dock. If it doesn't, stop and debug with superpowers:systematic-debugging.

- [ ] **Step 2: File eyeball tasks** (use the `eyeball` skill), one per check:
  1. "Panels start docked behind a hint": a fresh profile (clear `eyeball.layout`) shows the header, the canvas hint and the dock only, and the Queue chip badge equals the pending count.
  2. "Drag across the preview doesn't stall": open Preview and Queue, then drag Queue quickly back and forth over the preview iframe and resize Preview from its west edge. The window follows the pointer the whole time.
  3. "Bigger window, bigger text": resize Verdict and Services from small to large; the text grows and shrinks smoothly and nothing is cut off horizontally.
  4. "Terminal font follows the window": open Terminal and run `tput cols; tput lines`, resize the window, run it again. The numbers change, the text size changes, and the prompt is not garbled.
  5. "f and adopt open the Verdict window": with Verdict docked, press `f` (the note gets focus) and click "adopt into fail note" in Screening (the Verdict window opens with the text in the note).
  6. "Layout survives a reload": move and resize two windows, reload, and they're back where they were and stacked the same way.
  7. "Preview chip follows the task": select a dev-server task. The Preview chip is disabled with a tooltip and its window disappears. Select a preview task and it comes back in the same place.

- [ ] **Step 3: Update memory.** In `floating-windows-followup.md`, change "not started; plan not written yet" to "SHIPPED <date>; plan at docs/superpowers/plans/2026-10-01-floating-windows.md", and update its `MEMORY.md` line to match.
