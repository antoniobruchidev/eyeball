import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from './api'
import { useFileSends } from './useFileSends'
import type { InboxItem } from '../types'

vi.mock('./api', () => ({ fetchInbox: vi.fn() }))

const item = (id: number, kind: InboxItem['kind'] = 'file'): InboxItem => ({
  id, kind, session_id: null, created_at: '', first_line: '', message: null,
  path: `f${id}.py`, checkout: null, reason: null, is_dir: false,
})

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
    expect(onOpen.mock.calls.map(c => c[0].id)).toEqual([6, 7])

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
    expect(onOpen.mock.calls.map(c => c[0].id)).toEqual([3])
  })

  it('fetches nothing for anyone but the owner', async () => {
    const onOpen = vi.fn()
    const { result } = renderHook(() => useFileSends(false, onOpen))
    await result.current()
    await waitFor(() => expect(api.fetchInbox).not.toHaveBeenCalled())
    expect(onOpen).not.toHaveBeenCalled()
  })
})
