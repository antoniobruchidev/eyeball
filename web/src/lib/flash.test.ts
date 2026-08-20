import { describe, expect, it } from 'vitest'
import { flashContent } from './flash'

describe('flashContent', () => {
  it('names the task and the zone it landed in for a pass', () => {
    const { mark, text, zone } = flashContent({ kind: 'pass', title: 'Cart badge' })
    expect(mark).toBe('✓')
    expect(text).toBe('Passed · Cart badge')
    expect(zone).toBe('Verified')
  })

  it('names the task and the zone it landed in for a fail', () => {
    const { mark, text, zone } = flashContent({ kind: 'fail', title: 'Cart badge' })
    expect(mark).toBe('✕')
    expect(text).toBe('Failed · Cart badge')
    expect(zone).toBe('Awaiting fix')
  })

  it('claims no zone for an archive, which lands nowhere the rail shows', () => {
    expect(flashContent({ kind: 'archive', title: 'Cart badge' }).zone).toBeNull()
  })

  it('gives pass and fail distinct marks, so the message is never colour alone', () => {
    const pass = flashContent({ kind: 'pass', title: 't' })
    const fail = flashContent({ kind: 'fail', title: 't' })
    expect(pass.mark).not.toBe(fail.mark)
  })
})
