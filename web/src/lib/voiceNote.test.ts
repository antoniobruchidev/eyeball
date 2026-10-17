import { describe, expect, it } from 'vitest'
import { canRecord, MAX_NOTE_MS } from './voiceNote'

const supports = (types: string[]) => ({
  MediaRecorder: { isTypeSupported: (t: string) => types.includes(t) },
})

describe('canRecord', () => {
  it('is true only when audio/mp4 is supported', () => {
    expect(canRecord(supports(['audio/mp4']))).toBe(true)
    expect(canRecord(supports(['audio/webm']))).toBe(false)
  })
  it('is false without MediaRecorder', () => {
    expect(canRecord({})).toBe(false)
    expect(canRecord({ MediaRecorder: {} })).toBe(false)
  })
  it('caps a note at the server limit', () => {
    expect(MAX_NOTE_MS).toBe(120_000)
  })
})
