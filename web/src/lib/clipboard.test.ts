import { afterEach, describe, expect, it, vi } from 'vitest'
import { copyOnClick, writeClipboard } from './clipboard'

const setClipboard = (value: unknown) =>
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
const setExec = (value: unknown) =>
  Object.defineProperty(document, 'execCommand', { configurable: true, value })

afterEach(() => { setClipboard(undefined); setExec(undefined) })

describe('writeClipboard', () => {
  it('rejects rather than throws where the page has no clipboard (plain http)', async () => {
    setClipboard(undefined)
    await expect(writeClipboard('x')).rejects.toThrow()
  })
})

describe('copyOnClick', () => {
  it('uses the clipboard when the browser allows it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    setClipboard({ writeText })
    expect(await copyOnClick('hello')).toBe(true)
    expect(writeText).toHaveBeenCalledWith('hello')
  })
  it('copies the old way on plain http, gives focus back and leaves nothing behind', async () => {
    const button = document.body.appendChild(document.createElement('button'))
    button.focus()
    let selected = ''
    setExec(vi.fn(() => {
      const area = document.activeElement as HTMLTextAreaElement
      selected = area.value.slice(area.selectionStart, area.selectionEnd)
      return true
    }))
    expect(await copyOnClick('two\nlines')).toBe(true)
    expect(selected).toBe('two\nlines')
    expect(document.querySelector('textarea')).toBeNull()
    expect(document.activeElement).toBe(button)
    button.remove()
  })
  it('says so when neither way works', async () => {
    setExec(vi.fn(() => false))
    expect(await copyOnClick('x')).toBe(false)
  })
})
