import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as terminalLib from './terminal'
import { useHandoffWatch } from './useHandoffWatch'
import type { TerminalSession } from '../types'

vi.mock('./terminal', () => ({ listSessions: vi.fn() }))

const tab = (id: string, state: 'waiting' | 'running' | 'finished'): TerminalSession => ({
  id, created_at: '2026-10-21T10:00:00Z', exited: state === 'finished', exit_status: null,
  clients: 0, kept: true,
  handoff: { id: `h_${id}`, command: 'x', reason: 'r', state, outcome: null, exit_status: null },
})
const list = vi.mocked(terminalLib.listSessions)

beforeEach(() => list.mockReset())

describe('useHandoffWatch', () => {
  it('opens the window for a waiting handoff tab present at first load', async () => {
    list.mockResolvedValue([tab('a', 'waiting')])
    const open = vi.fn()
    renderHook(() => useHandoffWatch(true, open))
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1))
  })

  it('does not open it for a finished or running one present at first load', async () => {
    list.mockResolvedValue([tab('a', 'finished'), tab('b', 'running')])
    const open = vi.fn()
    renderHook(() => useHandoffWatch(true, open))
    await waitFor(() => expect(list).toHaveBeenCalled())
    await Promise.resolve()
    expect(open).not.toHaveBeenCalled()
  })

  it('drops an older listing that resolves after a newer one', async () => {
    list.mockResolvedValueOnce([])
    const open = vi.fn()
    const { result } = renderHook(() => useHandoffWatch(true, open))
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1))
    await Promise.resolve()
    let resolveOld!: (l: TerminalSession[]) => void
    list.mockReturnValueOnce(new Promise(r => { resolveOld = r }))
    list.mockResolvedValueOnce([tab('a', 'waiting')])
    act(() => { result.current.onEvent(); result.current.onEvent() })
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1))
    // The stale (empty) listing lands last; it must not become the baseline.
    await act(async () => { resolveOld([]) })
    list.mockResolvedValueOnce([tab('a', 'waiting')])
    act(() => result.current.onEvent())
    await act(async () => { await Promise.resolve() })
    expect(open).toHaveBeenCalledTimes(1)
  })
})
