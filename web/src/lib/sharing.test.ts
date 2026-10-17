import { describe, expect, it } from 'vitest'
import { shareState } from './sharing'
import type { Task } from '../types'

const t = (shared?: boolean) => ({ id: 1, shared }) as Task

describe('shareState', () => {
  it('is none for no tasks, unshared tasks and tasks from older servers', () => {
    expect(shareState([])).toBe('none')
    expect(shareState([t(false), t(undefined)])).toBe('none')
  })
  it('is all when every task is shared', () => {
    expect(shareState([t(true), t(true)])).toBe('all')
  })
  it('is some for a mix', () => {
    expect(shareState([t(true), t(false)])).toBe('some')
  })
})
