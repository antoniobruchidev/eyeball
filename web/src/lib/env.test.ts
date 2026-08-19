import { describe, expect, it } from 'vitest'
import { ENV_KEY_RE, isUsableKey, masked, withAddedRow } from './env'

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

describe('withAddedRow', () => {
  // The pure logic behind '+ Add a key'. Extracted out of EnvModal because
  // neither a prop nor a DOM event in this test harness can drive the
  // button's click handler — `added` is state internal to the component
  // with no entry point in its Props, and renderToStaticMarkup fires no
  // events. This is the only way left to exercise the fixed behavior
  // without writing a test that cannot fail.
  it('adds a second row when nothing has been typed on an empty file', () => {
    // Before the fix this returned length 1: appending to `added` (`[]`)
    // ignored the implicit blank row already on screen, so the button
    // looked like a no-op on exactly the file where it matters most.
    const shown = [{ key: '', value: '' }]
    expect(withAddedRow([], shown)).toHaveLength(2)
  })

  it('appends to drafts already in progress instead of the shown rows', () => {
    const added = [{ key: 'A', value: '1' }, { key: 'B', value: '2' }]
    expect(withAddedRow(added, [])).toHaveLength(3)
  })
})
