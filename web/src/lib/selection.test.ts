import { describe, expect, it } from 'vitest'
import { allSelected, prune, toggle, withAll } from './selection'

describe('selection', () => {
  it('toggle adds then removes without mutating the input', () => {
    const empty = new Set<number>()
    const one = toggle(empty, 3)
    expect([...one]).toEqual([3])
    expect(empty.size).toBe(0)
    expect([...toggle(one, 3)]).toEqual([])
  })

  it('withAll selects and clears the visible ids only', () => {
    const sel = withAll(new Set([99]), [1, 2], true)
    expect([...sel].sort()).toEqual([1, 2, 99])
    expect([...withAll(sel, [1, 2], false)]).toEqual([99])
  })

  it('prune drops ids that left the pending list', () => {
    // The SSE refresh that moves a task out of pending must also take it
    // out of the selection, or the count on the button lies.
    expect([...prune(new Set([1, 2]), [2])]).toEqual([2])
  })

  it('allSelected is false for an empty visible list', () => {
    expect(allSelected(new Set([1]), [])).toBe(false)
    expect(allSelected(new Set([1, 2]), [1, 2])).toBe(true)
    expect(allSelected(new Set([1]), [1, 2])).toBe(false)
  })
})
