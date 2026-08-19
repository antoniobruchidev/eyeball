import { describe, expect, it } from 'vitest'
import { isEdited } from './config'

describe('isEdited', () => {
  it('is false when nobody typed, so a blur writes nothing', () => {
    // The bug: onBlur fires on focus loss regardless, so a stale tab wrote
    // its old value back over a newer one just for being clicked into.
    expect(isEdited('http://localhost:3000', 'http://localhost:3000')).toBe(false)
  })

  it('is true once the field differs from what the server gave us', () => {
    expect(isEdited('http://localhost:5173', 'http://localhost:3000')).toBe(true)
  })

  it('treats an emptied field as an edit, so the server can reject it', () => {
    // Clearing it is intent; the server answers 400 and the human sees why.
    expect(isEdited('', 'http://localhost:3000')).toBe(true)
  })
})
