import { describe, expect, it, vi } from 'vitest'
import { Terminal } from '@xterm/xterm'
import { attachOsc52Copy, osc52Text } from './osc52'

const b64 = (s: string) => btoa(String.fromCharCode(...new TextEncoder().encode(s)))

describe('osc52Text', () => {
  it('decodes a clipboard write as UTF-8', () => {
    expect(osc52Text(`c;${b64('ciao è così')}`)).toBe('ciao è così')
  })
  it('accepts any selection target, including none', () => {
    expect(osc52Text(`p;${b64('x')}`)).toBe('x')
    expect(osc52Text(`;${b64('y')}`)).toBe('y')
  })
  it('never answers a read request', () => {
    expect(osc52Text('c;?')).toBeNull()
  })
  it('ignores malformed or empty payloads', () => {
    expect(osc52Text('no-separator')).toBeNull()
    expect(osc52Text('c;')).toBeNull()
    expect(osc52Text('c;***not base64***')).toBeNull()
  })
  it('ignores a payload over the size cap', () => {
    expect(osc52Text(`c;${'A'.repeat(2 * 1024 * 1024)}`)).toBeNull()
  })
})

describe('attachOsc52Copy', () => {
  it('writes what the program copies to the clipboard', async () => {
    const term = new Terminal()
    const writeText = vi.fn().mockResolvedValue(undefined)
    attachOsc52Copy(term, writeText)
    await new Promise<void>(r => term.write(`\x1b]52;c;${b64('hello')}\x07`, r))
    expect(writeText).toHaveBeenCalledWith('hello')
    term.dispose()
  })
  it('does not reach the clipboard for a read request', async () => {
    const term = new Terminal()
    const writeText = vi.fn().mockResolvedValue(undefined)
    attachOsc52Copy(term, writeText)
    await new Promise<void>(r => term.write('\x1b]52;c;?\x07', r))
    expect(writeText).not.toHaveBeenCalled()
    term.dispose()
  })
  it('hands over the text when the browser refuses the copy', async () => {
    const term = new Terminal()
    const onRefused = vi.fn()
    attachOsc52Copy(term, vi.fn().mockRejectedValue(new Error('no click')), onRefused)
    await new Promise<void>(r => term.write(`\x1b]52;c;${b64('hello')}\x07`, r))
    await vi.waitFor(() => expect(onRefused).toHaveBeenCalledWith('hello'))
    term.dispose()
  })
})
