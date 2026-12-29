import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { copyOnClick } from '../lib/clipboard'
import { CopyButton } from './CopyButton'

vi.mock('../lib/clipboard', () => ({ copyOnClick: vi.fn() }))
const copy = vi.mocked(copyOnClick)

beforeEach(() => { vi.useFakeTimers(); copy.mockReset().mockResolvedValue(true) })
afterEach(() => { vi.useRealTimers() })

const click = () => act(async () => { fireEvent.click(screen.getByRole('button')) })
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

describe('CopyButton', () => {
  it('is a named button that says what it copies', () => {
    const { unmount } = render(<CopyButton text="x" what="code" />)
    const button = screen.getByRole('button', { name: 'Copy code' })
    expect(button.getAttribute('type')).toBe('button')
    expect(button.textContent).toBe('Copy')
    unmount()
    render(<CopyButton text="x" what="reply" />)
    expect(screen.getByRole('button', { name: 'Copy reply' }).textContent).toBe('Copy')
  })

  it('is not there for an empty text, which plain http could not copy', () => {
    const { container, rerender } = render(<CopyButton text="" what="code" />)
    expect(container.innerHTML).toBe('')
    rerender(<CopyButton text=" " what="code" />)
    expect(screen.getByRole('button', { name: 'Copy code' })).toBeTruthy()
  })

  it('copies its text and announces "Copied" for two seconds', async () => {
    render(<CopyButton text={'  a\n\n\tb'} what="code" />)
    const status = screen.getByRole('status')
    expect(status.textContent).toBe('')
    await click()
    expect(copy).toHaveBeenCalledWith('  a\n\n\tb')
    expect(screen.getByRole('button', { name: 'Copied' }).textContent).toBe('Copied')
    expect(status.textContent).toBe('Copied')
    await wait(1999)
    expect(status.textContent).toBe('Copied')
    await wait(1)
    expect(status.textContent).toBe('')
    expect(screen.getByRole('button', { name: 'Copy code' }).textContent).toBe('Copy')
  })

  it('gives the second of two quick clicks its own two seconds', async () => {
    render(<CopyButton text="x" what="code" />)
    await click()
    await wait(1500)
    await click()
    await wait(1500)
    expect(screen.getByRole('status').textContent).toBe('Copied')
    expect(vi.getTimerCount()).toBe(1)
  })

  it('says to select the text when the browser refuses', async () => {
    copy.mockResolvedValue(false)
    render(<CopyButton text="x" what="code" />)
    await click()
    expect(screen.getByRole('status').textContent).toBe('Select the text and copy it.')
    expect(screen.getByRole('button', { name: 'Copy code' }).textContent).toBe('Copy')
  })

  it('leaves no timer when it goes away after or during a copy', async () => {
    const first = render(<CopyButton text="x" what="code" />)
    await click()
    first.unmount()
    expect(vi.getTimerCount()).toBe(0)

    let finish = (_done: boolean) => {}
    copy.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const second = render(<CopyButton text="x" what="code" />)
    await click()
    second.unmount()
    await act(async () => { finish(true) })
    expect(vi.getTimerCount()).toBe(0)
  })
})
