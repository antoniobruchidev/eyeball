import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ShareButton } from './ShareButton'
import * as api from '../lib/api'
import type { Task } from '../types'

const t = (id: number, shared: boolean) => ({ id, shared }) as Task

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(api, 'shareTasks').mockResolvedValue({ changed: 1 })
})

describe('ShareButton', () => {
  it('says Share when nothing is shared and shares all of them', async () => {
    const onDone = vi.fn()
    render(<ShareButton scope="role admin" tasks={[t(1, false), t(2, false)]} onDone={onDone} />)
    const button = screen.getByRole('button', { name: 'Share role admin with testers' })
    expect(button.textContent).toContain('Share')
    expect(screen.queryByText('some shared')).toBeNull()
    fireEvent.click(button)
    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(api.shareTasks).toHaveBeenCalledWith([1, 2], true)
  })

  it('says Share with a marker for a mix, and shares them all', () => {
    render(<ShareButton scope="page /cart" tasks={[t(1, true), t(2, false)]} onDone={() => {}} />)
    expect(screen.getByRole('button', { name: 'Share page /cart with testers' }).textContent).toBe('Share')
    expect(screen.getByText('some shared')).toBeTruthy()
    fireEvent.click(screen.getByRole('button'))
    expect(api.shareTasks).toHaveBeenCalledWith([1, 2], true)
  })

  it('says Unshare when all are shared and unshares them', () => {
    render(<ShareButton scope="task #12" tasks={[t(12, true)]} onDone={() => {}} />)
    const button = screen.getByRole('button', { name: 'Unshare task #12 with testers' })
    expect(button.textContent).toBe('Unshare')
    fireEvent.click(button)
    expect(api.shareTasks).toHaveBeenCalledWith([12], false)
  })

  it('renders nothing without tasks', () => {
    const { container } = render(<ShareButton scope="x" tasks={[]} onDone={() => {}} />)
    expect(container.innerHTML).toBe('')
  })
})
