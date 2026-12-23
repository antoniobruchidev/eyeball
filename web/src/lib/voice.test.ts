import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatElapsed, sendVoice, VoiceError, voiceBlocker } from './voice'

afterEach(() => vi.restoreAllMocks())

const RecorderStub = class {}

describe('voiceBlocker', () => {
  it('needs a secure context', () => {
    expect(voiceBlocker({ isSecureContext: false, navigator: { mediaDevices: { getUserMedia: () => {} } }, MediaRecorder: RecorderStub }))
      .toBe('voice needs HTTPS — see README')
  })
  it('needs getUserMedia and MediaRecorder', () => {
    expect(voiceBlocker({ isSecureContext: true, navigator: {}, MediaRecorder: RecorderStub }))
      .toBe('this browser cannot record audio')
    expect(voiceBlocker({ isSecureContext: true, navigator: { mediaDevices: { getUserMedia: () => {} } } }))
      .toBe('this browser cannot record audio')
  })
  it('is null when recording can work', () => {
    expect(voiceBlocker({ isSecureContext: true, navigator: { mediaDevices: { getUserMedia: () => {} } }, MediaRecorder: RecorderStub }))
      .toBeNull()
  })
})

describe('formatElapsed', () => {
  it('reads as minutes and seconds', () => {
    expect(formatElapsed(0)).toBe('0:00')
    expect(formatElapsed(65_400)).toBe('1:05')
  })
})

describe('sendVoice', () => {
  it('POSTs the clip with the dashboard header to the session route', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ text: 'hi', injected: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    const clip = new Blob(['x'], { type: 'audio/webm' })
    await expect(sendVoice('abc', clip)).resolves.toEqual({ text: 'hi', injected: true })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/terminal/sessions/abc/voice?proof=1')
    expect(init.method).toBe('POST')
    expect(init.headers['x-eyeball-dashboard']).toBe('1')
    expect(init.body).toBe(clip)
  })
  it('carries the server detail and any transcript on failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: 'the terminal session ended', text: 'my words' }), { status: 409 })))
    const error = await sendVoice('abc', new Blob(['x'])).catch(e => e)
    expect(error).toBeInstanceOf(VoiceError)
    expect(error.message).toBe('the terminal session ended')
    expect(error.transcript).toBe('my words')
  })
})
