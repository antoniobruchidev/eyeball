import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from './api'
import { useFileSends } from './useFileSends'
import type { InboxItem } from '../types'

vi.mock('./api', () => ({ fetchInbox: vi.fn() }))

// Server ids are random text; only created_at orders them.
const ID = ['f_9c01', 'f_0a7e', 'f_ff12', 'f_3b44', 'f_00d1', 'f_e5e5', 'f_7a20', 'f_1c3d', 'f_b0b0', 'r_5150']
const item = (n: number, kind: InboxItem['kind'] = 'file'): InboxItem => ({
  id: kind === 'file' ? ID[n] : `r_${n}`, kind, session_id: null,
  created_at: `2026-10-20T10:00:0${n}+00:00`, first_line: '', message: null,
  path: `f${n}.py`, checkout: null, reason: null, is_dir: false,
})
const opened = (fn: ReturnType<typeof vi.fn>) => fn.mock.calls.map(c => (c[0] as InboxItem).path)

beforeEach(() => vi.clearAllMocks())

describe('useFileSends', () => {
  it('treats what is already there as seen and opens only newer files, oldest first', async () => {
    vi.mocked(api.fetchInbox)
      .mockResolvedValueOnce({ items: [item(5)] })
      .mockResolvedValueOnce({ items: [item(5)] })
    const onOpen = vi.fn()
    const { result } = renderHook(() => useFileSends(true, onOpen))
    await result.current()
    expect(onOpen).not.toHaveBeenCalled()

    vi.mocked(api.fetchInbox).mockResolvedValueOnce({ items: [item(7), item(5), item(6), item(9, 'reply')] })
    await result.current()
    expect(opened(onOpen)).toEqual(['f6.py', 'f7.py'])

    vi.mocked(api.fetchInbox).mockResolvedValueOnce({ items: [item(7), item(6)] })
    await result.current()
    expect(onOpen).toHaveBeenCalledTimes(2)
  })

  it('opens nothing from the backlog when the first read failed', async () => {
    vi.mocked(api.fetchInbox)
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValueOnce({ items: [item(1), item(2)] })
      .mockResolvedValueOnce({ items: [item(1), item(2), item(3)] })
    const onOpen = vi.fn()
    const { result } = renderHook(() => useFileSends(true, onOpen))
    await result.current()
    expect(onOpen).not.toHaveBeenCalled()
    await result.current()
    expect(opened(onOpen)).toEqual(['f3.py'])
  })

  it('opens a send whose random id sorts below the ones already seen', async () => {
    vi.mocked(api.fetchInbox)
      .mockResolvedValueOnce({ items: [item(2)] }) // f_ff12
      .mockResolvedValueOnce({ items: [item(4), item(2)] }) // f_00d1 is newer
    const onOpen = vi.fn()
    const { result } = renderHook(() => useFileSends(true, onOpen))
    await result.current()
    expect(opened(onOpen)).toEqual(['f4.py'])
  })

  it('fetches nothing for anyone but the owner', async () => {
    const onOpen = vi.fn()
    const { result } = renderHook(() => useFileSends(false, onOpen))
    await result.current()
    await waitFor(() => expect(api.fetchInbox).not.toHaveBeenCalled())
    expect(onOpen).not.toHaveBeenCalled()
  })
})
