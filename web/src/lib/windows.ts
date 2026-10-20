/**
 * The dashboard's window layout as plain data: which panels are open, where,
 * how big, and which is on top. Everything here is pure except the two
 * storage functions at the bottom, so the geometry can be tested without a
 * DOM that knows how to drag.
 */

export type PanelId =
  | 'queue' | 'preview' | 'services' | 'terminal' | 'devices' | 'room' | 'commands' | 'hidden' | 'files'

export const PANELS: PanelId[] = [
  'queue', 'preview', 'services', 'terminal', 'devices', 'room', 'commands', 'hidden', 'files',
]

/** A service's log, detached from the Services panel into its own window.
 * One per service, keyed by name; collapsing it puts the log back. */
export type LogId = `log:${string}`
export type WindowId = PanelId | LogId | ViewId

/** A repo file open read-only, one window per (checkout, path). The target
 * is JSON after the prefix so a path with any character round-trips. */
export type ViewId = `view:${string}`
export const viewId = (checkout: string | null, path: string): ViewId =>
  `view:${JSON.stringify([checkout, path])}`
export function viewTarget(id: ViewId): { checkout: string | null; path: string } {
  const [checkout, path] = JSON.parse(id.slice(5)) as [string | null, string]
  return { checkout, path }
}
export const isViewId = (v: unknown): v is ViewId => {
  if (typeof v !== 'string' || !v.startsWith('view:')) return false
  try {
    const t: unknown = JSON.parse(v.slice(5))
    return Array.isArray(t) && t.length === 2 && typeof t[1] === 'string' &&
      (t[0] === null || typeof t[0] === 'string')
  } catch {
    return false
  }
}
/** Windows that exist only while open: they leave `order` when closed. */
const isDynamic = (v: unknown): v is LogId | ViewId => isLogId(v) || isViewId(v)

export const logId = (service: string): LogId => `log:${service}`
export const isPanel = (v: unknown): v is PanelId => PANELS.includes(v as PanelId)
export const isLogId = (v: unknown): v is LogId =>
  typeof v === 'string' && v.startsWith('log:') && v.length > 4
export const logName = (id: LogId) => id.slice(4)
const isWindow = (v: unknown): v is WindowId => isPanel(v) || isDynamic(v)

export const PANEL_TITLES: Record<PanelId, string> = {
  queue: 'Queue',
  preview: 'Preview',
  services: 'Services',
  terminal: 'Terminal',
  devices: 'Devices',
  room: 'Room',
  commands: "Claude's commands",
  hidden: 'Hidden programs',
  files: 'Files',
}

/** The size at which a panel's content renders at scale 1. Fixed numbers
 * rather than a fraction of the viewport, so the same window size reads the
 * same on every monitor. */
export const BASE_SIZE: Record<PanelId, { w: number; h: number }> = {
  // The list and the attached verdict pane side by side.
  queue: { w: 840, h: 600 },
  preview: { w: 900, h: 600 },
  services: { w: 900, h: 360 },
  terminal: { w: 900, h: 320 },
  devices: { w: 760, h: 420 },
  room: { w: 520, h: 600 },
  commands: { w: 640, h: 520 },
  hidden: { w: 380, h: 280 },
  files: { w: 430, h: 600 },
}

export const LOG_SIZE = { w: 640, h: 360 }
export const VIEW_SIZE = { w: 640, h: 520 }
/** Open file viewers at once; opening another closes the oldest. */
export const MAX_VIEWS = 6

export function baseSize(id: WindowId): { w: number; h: number } {
  if (isViewId(id)) return VIEW_SIZE
  return isLogId(id) ? LOG_SIZE : BASE_SIZE[id]
}

export interface Rect { x: number; y: number; w: number; h: number }
export interface Bounds { w: number; h: number }

export interface Layout {
  open: WindowId[]
  /** Back to front. Always holds every panel exactly once, and each
   * detached log while it is open. */
  order: WindowId[]
  rects: Partial<Record<WindowId, Rect>>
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

/** `stagger` steps a new log window down and left of the ones already
 * open, so detaching a second one never lands exactly on the first. */
export function defaultRect(id: WindowId, b: Bounds, stagger = 0): Rect {
  const { w, h } = baseSize(id)
  const at = (x: number, y: number): Rect => ({ x, y, w, h })
  if (isDynamic(id)) return at(b.w - w - 16 - stagger * 28, 16 + stagger * 28)
  switch (id) {
    case 'queue': return at(16, 16)
    case 'preview': {
      // Beside the Queue, narrowed to what is left of the canvas: on top of
      // it, the page under review would hide the Pass and Fail buttons.
      const x = 16 + BASE_SIZE.queue.w + 16
      return { x, y: 16, w: Math.max(MIN_W, Math.min(w, b.w - x - 16)), h }
    }
    case 'services': return at(16, 16)
    case 'terminal': return at(16, b.h - h - 16)
    case 'devices': return at(16, 16)
    case 'room': return at(b.w - w - 16, 16)
    case 'commands': {
      // Beside the terminal, bottom-aligned with it and narrowed to what is
      // left of the canvas, so the command and Claude's screen read together.
      const x = 16 + BASE_SIZE.terminal.w + 16
      return { x, y: Math.max(16, b.h - h - 16), w: Math.max(MIN_W, Math.min(w, b.w - x - 16)), h }
    }
    case 'hidden': return at(b.w - w - 16, b.h - h - 16)
    case 'files': return at(16, 16)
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

export function focusPanel(l: Layout, id: WindowId): Layout {
  if (l.order[l.order.length - 1] === id) return l
  return { ...l, order: [...l.order.filter(p => p !== id), id] }
}

export function setRect(l: Layout, id: WindowId, r: Rect): Layout {
  return { ...l, rects: { ...l.rects, [id]: r } }
}

export function openPanel(l: Layout, id: WindowId, b: Bounds): Layout {
  const stagger = l.open.filter(isDynamic).length
  const rect = clampRect(l.rects[id] ?? defaultRect(id, b, stagger), b)
  let open = l.open.includes(id) ? l.open : [...l.open, id]
  let order = l.order
  let rects = l.rects
  if (isViewId(id)) {
    // The viewer furthest back in the stacking order goes: the one least
    // recently used, not the one opened first. The new one is never it.
    const rank = (v: WindowId) => (v === id ? Infinity : order.indexOf(v))
    const views = open.filter(isViewId).sort((a, b) => rank(a) - rank(b))
    const drop = views.slice(0, Math.max(0, views.length - MAX_VIEWS))
    if (drop.length) {
      open = open.filter(p => !drop.includes(p as ViewId))
      order = order.filter(p => !drop.includes(p as ViewId))
      rects = Object.fromEntries(Object.entries(rects).filter(([k]) => !drop.includes(k as ViewId)))
    }
  }
  return focusPanel({ ...setRect({ ...l, rects }, id, rect), open, order }, id)
}

/** A panel keeps its place in the stacking order while docked; a log or
 * file window leaves it, so the order does not grow with every service ever
 * detached. Both keep their rect, to come back where they were. */
export function closePanel(l: Layout, id: WindowId): Layout {
  const open = l.open.filter(p => p !== id)
  if (isViewId(id)) {
    // A viewer has no place worth coming back to, and the next file is a
    // different window: its rect would only pile up in storage.
    const rects = Object.fromEntries(Object.entries(l.rects).filter(([k]) => k !== id))
    return { ...l, open, order: l.order.filter(p => p !== id), rects }
  }
  return isLogId(id) ? { ...l, open, order: l.order.filter(p => p !== id) } : { ...l, open }
}

/** Relative to the canvas, which isolates its own stacking context — so
 * these never compete with the modal or the flash toast. */
export function zIndexOf(l: Layout, id: WindowId): number {
  return 1 + l.order.indexOf(id)
}

export function contentScale(r: Rect, id: WindowId): number {
  const base = baseSize(id)
  const s = Math.sqrt((r.w * r.h) / (base.w * base.h))
  return Math.round(clamp(s, 0.85, 1.6) * 100) / 100
}

const KEY = 'eyeball.layout'
/** Bumped when panel sizes change meaning. Rects saved under another
 * version are dropped (open panels are kept), so they reopen at the new
 * defaults instead of at a size the content no longer fits. */
const LAYOUT_VERSION = 2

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
    let open = [...new Set(Array.isArray(parsed.open) ? parsed.open.filter(isWindow) : [])]
    const views = open.filter(isViewId)
    if (views.length > MAX_VIEWS) {
      const drop = views.slice(0, views.length - MAX_VIEWS)
      open = open.filter(id => !drop.includes(id as ViewId))
    }
    const stored = Array.isArray(parsed.order)
      ? parsed.order.filter(v => isPanel(v) || (isDynamic(v) && open.includes(v)))
      : []
    const order: WindowId[] = [
      ...new Set(stored),
      ...PANELS.filter(p => !stored.includes(p)),
      ...open.filter(id => isDynamic(id) && !stored.includes(id)),
    ]
    const rects: Layout['rects'] = {}
    const current = (parsed as { v?: unknown }).v === LAYOUT_VERSION
    const rawRects = (current ? parsed.rects ?? {} : {}) as Record<string, unknown>
    for (const [id, rect] of Object.entries(rawRects)) {
      if (isWindow(id) && isRect(rect) && (!isViewId(id) || open.includes(id))) rects[id] = rect
    }
    return { open, order, rects }
  } catch {
    return EMPTY_LAYOUT
  }
}

export function writeLayout(l: Layout) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify({ ...l, v: LAYOUT_VERSION }))
  } catch {
    // The layout just doesn't survive a reload this session.
  }
}
