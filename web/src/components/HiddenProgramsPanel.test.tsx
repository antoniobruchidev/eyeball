import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as commands from '../lib/commands'
import { HiddenProgramsPanel } from './HiddenProgramsPanel'

vi.mock('../lib/commands', async importOriginal => ({
  ...(await importOriginal<typeof import('../lib/commands')>()),
  listMuted: vi.fn(),
  unmute: vi.fn(),
}))
afterEach(() => { cleanup(); vi.resetAllMocks() })

describe('HiddenProgramsPanel', () => {
  it('hidden_panel_show_again_unmutes', async () => {
    vi.mocked(commands.listMuted)
      .mockResolvedValueOnce([{ program: 'git', since: '2026-10-19T10:00:00+00:00', skipped: 3 }])
      .mockResolvedValue([])
    vi.mocked(commands.unmute).mockResolvedValue({ ok: true })
    const onCount = vi.fn()
    const onChanged = vi.fn()
    render(<HiddenProgramsPanel onCount={onCount} onChanged={onChanged} />)
    expect(await screen.findByText('git')).toBeTruthy()
    expect(screen.getByText(/3 commands not shown/)).toBeTruthy()
    expect(onCount).toHaveBeenLastCalledWith(1)
    fireEvent.click(screen.getByRole('button', { name: 'Show again' }))
    await waitFor(() => expect(commands.unmute).toHaveBeenCalledWith('git'))
    expect(await screen.findByText('Nothing hidden. Every command Claude runs opens here.')).toBeTruthy()
    expect(onCount).toHaveBeenLastCalledWith(0)
    expect(onChanged).toHaveBeenCalled()
  })
})
