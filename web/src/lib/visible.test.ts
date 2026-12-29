import { describe, expect, it } from 'vitest'
import { hiddenIn, visible, visibleParts } from './visible'

describe('visible', () => {
  it('leaves plain text, other alphabets, line breaks and tabs as they are', () => {
    const text = 'if x; then\n\techo "caffè 日本 שלום 🙂 ⚠️"\nfi'
    expect(visible(text)).toBe(text)
  })

  it('writes out what does not print, turns the direction or takes no room', () => {
    expect(visible('a\u202eb\x1b[2K\r\u200b\u00a0\u{e0001}\ud800')).toBe('a\\u202eb\\x1b[2K\\r\\u200b\\xa0\\U000e0001\\ud800')
    // Blank, though Unicode counts them as letters, signs or marks.
    expect(visible('a\u3164\u2800\u034fb\ufe0f')).toBe('a\\u3164\\u2800\\u034fb\\ufe0f')
  })

  it('writes out line breaks and tabs too where a text has to be on one line', () => {
    expect(visible('/safe\n/etc\t', true)).toBe('/safe\\n/etc\\t')
  })

  it('tells a code from the same letters in the text', () => {
    expect(visibleParts('\\u202e\u202ex')).toEqual([
      { text: '\\u202e', code: false }, { text: '\\u202e', code: true }, { text: 'x', code: false },
    ])
  })
})

describe('hiddenIn', () => {
  it('names each hidden character as often as it is there', () => {
    expect(hiddenIn('a\u202eb\u200b\u200bc\x1b')).toEqual(['\\u202e', '\\u200b', '\\u200b', '\\x1b'])
    expect(hiddenIn('plain\n\ttext, è, 日本, ❤\ufe0f')).toEqual([])
  })

  it('passes over line ends of Windows, but no other return', () => {
    expect(hiddenIn('a\r\nb')).toEqual([])
    expect(hiddenIn('a\rb')).toEqual(['\\r'])
  })

  it('passes over what joins a picture, but not the same elsewhere', () => {
    expect(hiddenIn('👩🏽\u200d💻 👨\u200d👩\u200d👧 🏳\ufe0f\u200d🌈')).toEqual([])
    expect(hiddenIn('a\u200db 👩\u200d')).toEqual(['\\u200d', '\\u200d'])
  })

  it('counts a space that does not break only in code, where it is an error', () => {
    expect(hiddenIn('«\u00a0oui\u202f»')).toEqual([])
    expect(hiddenIn('ls\u00a0-l', true)).toEqual(['\\xa0'])
  })
})
