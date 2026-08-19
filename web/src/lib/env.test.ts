import { describe, expect, it } from 'vitest'
import { ENV_KEY_RE, isUsableKey, masked } from './env'

describe('masked', () => {
  it('hides the value without hinting at its length', () => {
    // A mask that tracked length would leak how long the secret is, which
    // is exactly the kind of thing you cannot un-leak from a screenshot.
    expect(masked('short')).toBe(masked('a-very-long-secret-value'))
  })

  it('is not empty, so a masked row still looks like it holds something', () => {
    expect(masked('x').length).toBeGreaterThan(0)
  })

  it('masks an empty value too, rather than revealing that it is empty', () => {
    expect(masked('')).toBe(masked('anything'))
  })
})

describe('isUsableKey', () => {
  it('accepts the shape the server accepts', () => {
    expect(isUsableKey('DB_HOST')).toBe(true)
    expect(isUsableKey('_private')).toBe(true)
  })

  it('rejects what the server would reject, so the modal can say so first', () => {
    expect(isUsableKey('1BAD')).toBe(false)
    expect(isUsableKey('has space')).toBe(false)
    expect(isUsableKey('a=b')).toBe(false)
    expect(isUsableKey('')).toBe(false)
  })

  it('is the same rule the server uses', () => {
    expect(ENV_KEY_RE.source).toBe('^[A-Za-z_][A-Za-z0-9_]*$')
  })

  it('keeps the $ anchor, unlike its Python counterpart', () => {
    // Python's `$` also matches just before a trailing newline, which was a
    // real line-injection path there (fixed by switching to `\Z`). JS's `$`
    // has no such quirk without the `m` flag, so no such rewrite is needed
    // here — this pins that fact against a future "helpful" sync.
    expect(ENV_KEY_RE.test('FOO\n')).toBe(false)
  })
})
