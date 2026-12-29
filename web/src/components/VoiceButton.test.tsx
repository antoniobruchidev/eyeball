import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { VoiceButton, VoiceOff } from './VoiceButton'
import * as lockLib from '../lib/terminalLock'

class FakeRecorder {
  static last: FakeRecorder | null = null
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  stream: MediaStream
  constructor(stream: MediaStream) { this.stream = stream; FakeRecorder.last = this }
  start() {}
  stop() {
    this.ondataavailable?.({ data: new Blob(['clip'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

let track: { stop: ReturnType<typeof vi.fn> }
let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  track = { stop: vi.fn() }
  Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
  Object.defineProperty(navigator, 'mediaDevices', {
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [track] }) },
    configurable: true,
  })
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify({ text: 'run the tests', injected: true }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function record(sessionId = 'abc') {
  const view = render(<VoiceButton sessionId={sessionId} />)
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'record a voice message' })) })
  return view
}

describe('VoiceButton with onText', () => {
  const button = () => screen.getByRole('button')
  const speak = async (answer: Response) => {
    fetchMock.mockResolvedValue(answer)
    const onText = vi.fn()
    render(<VoiceButton sessionId="c_1" onText={onText} />)
    button().focus()
    await act(async () => { fireEvent.click(button()) })
    expect(button().getAttribute('aria-label')).toBe('stop recording')
    await act(async () => { fireEvent.click(button()) })
    return onText
  }

  it('hands on the words, and sends nothing', async () => {
    const onText = await speak(new Response(JSON.stringify({ text: 'run the tests' })))
    expect(onText.mock.calls).toEqual([['run the tests']])
    expect(fetchMock.mock.calls.map(call => call[0])).toEqual(['/api/chats/c_1/voice'])
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('says that nothing was heard', async () => {
    const onText = await speak(new Response(JSON.stringify({ text: ' ' })))
    expect(onText).not.toHaveBeenCalled()
    expect(screen.getByRole('status').textContent).toBe('nothing heard')
  })

  it('says why a clip was refused', async () => {
    const onText = await speak(new Response(JSON.stringify({ detail: 'the recording is empty' }), { status: 422 }))
    expect(onText).not.toHaveBeenCalled()
    expect(screen.getByRole('status').textContent).toBe('the recording is empty')
  })

  describe('and what becomes of the clip', () => {
    const told: unknown[] = []
    const begin = async () => {
      told.length = 0
      const view = render(<VoiceButton
        sessionId="c_1" onText={text => told.push(text)} onBusy={busy => told.push(busy)}
        onKeep={clip => told.push(clip)} onLost={why => told.push(`lost: ${why}`)}
      />)
      await act(async () => { fireEvent.click(button()) })
      return view
    }
    const stop = () => act(async () => { fireEvent.click(button()) })
    const lock = () => new Response(JSON.stringify({ detail: 'locked', locked: true }), { status: 403 })

    it('says that it is busy from the first click to the words', async () => {
      fetchMock.mockResolvedValue(new Response(JSON.stringify({ text: 'words' })))
      await begin()
      expect(told).toEqual([true])
      await stop()
      expect(told).toEqual([true, 'words', false])
    })

    it('is not busy any more after a refusal', async () => {
      ;(navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('denied'))
      await begin()
      expect(told).toEqual([true, false])
    })

    it('hands on a clip that was refused for the lock', async () => {
      fetchMock.mockResolvedValue(lock())
      await begin()
      await stop()
      expect(told).toEqual([true, expect.any(Blob), false])
      expect(screen.queryByRole('status')).toBeNull()
    })

    it.each(['recording', 'waiting for the words'])('goes on when the button goes away while %s', async when => {
      let answer = (_: Response) => {}
      fetchMock.mockReturnValue(new Promise(resolve => { answer = resolve }))
      const view = await begin()
      if (when !== 'recording') await stop()
      view.unmount()
      expect(track.stop).toHaveBeenCalled()
      await act(async () => answer(new Response(JSON.stringify({ text: 'words' }))))
      expect(told).toEqual([true, 'words', false])
    })

    it.each([
      [{ text: '' }, 200, 'lost: nothing heard'], [{ detail: 'There is no such chat.' }, 404, 'lost: There is no such chat.'],
    ])('says why there are no words when the button has gone: %j', async (body, status, said) => {
      fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status }))
      const view = await begin()
      view.unmount()
      await act(async () => {})
      expect(told).toEqual([true, said, false])
    })
  })

  it('keeps the focus while the clip is away, and takes no click then', async () => {
    fetchMock.mockReturnValue(new Promise(() => {}))
    render(<VoiceButton sessionId="c_1" onText={() => {}} />)
    button().focus()
    await act(async () => { fireEvent.click(button()) })
    await act(async () => { fireEvent.click(button()) })
    await act(async () => { fireEvent.click(button()) })
    expect(document.activeElement).toBe(button())
    expect(button().hasAttribute('disabled')).toBe(false)
    expect(button().getAttribute('aria-disabled')).toBe('true')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('VoiceButton', () => {
  it('is disabled with the reason on an insecure page', () => {
    Object.defineProperty(window, 'isSecureContext', { value: false, configurable: true })
    render(<VoiceButton sessionId="abc" />)
    const button = screen.getByRole('button')
    expect(button).toHaveProperty('disabled', true)
    expect(button.getAttribute('title')).toBe('voice needs HTTPS — see README')
  })

  it('records, sends to the session and shows what was sent', async () => {
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('sent: run the tests'))
    expect(fetchMock.mock.calls[0][0]).toBe('/api/terminal/sessions/abc/voice?proof=1')
    expect(track.stop).toHaveBeenCalled()
  })

  it('sends to the session that was active when recording started', async () => {
    const view = await record('abc')
    view.rerender(<VoiceButton sessionId="def" />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(fetchMock.mock.calls[0][0]).toBe('/api/terminal/sessions/abc/voice?proof=1')
  })

  it('says nothing was heard for an empty transcript', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ text: '', injected: false }), { status: 200 }))
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('nothing heard'))
  })

  it('keeps the words when the session ended meanwhile', async () => {
    fetchMock.mockResolvedValue(new Response(
      JSON.stringify({ detail: 'the terminal session ended while you were talking; nothing was sent', text: 'my words' }),
      { status: 409 }))
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('you said: my words'))
  })

  it('reports a refused microphone instead of getting stuck', async () => {
    ;(navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('denied'))
    await record()
    expect(screen.getByRole('status').textContent).toBe('microphone permission was refused')
    expect(screen.getByRole('button', { name: 'record a voice message' })).toBeTruthy()
  })

  it('releases the microphone when unmounted mid-recording', async () => {
    const view = await record()
    view.unmount()
    expect(track.stop).toHaveBeenCalled()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('releases a stream that arrives after unmount', async () => {
    let resolve!: (s: unknown) => void
    ;(navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>).mockReturnValue(
      new Promise(r => { resolve = r }))
    FakeRecorder.last = null
    const view = render(<VoiceButton sessionId="abc" />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'record a voice message' })) })
    view.unmount()
    await act(async () => { resolve({ getTracks: () => [track] }) })
    expect(track.stop).toHaveBeenCalled()
    expect(FakeRecorder.last).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('ignores a second tap while the permission prompt is pending', async () => {
    const getUserMedia = navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>
    getUserMedia.mockReturnValue(new Promise(() => {}))
    render(<VoiceButton sessionId="abc" />)
    const button = screen.getByRole('button', { name: 'record a voice message' })
    await act(async () => { fireEvent.click(button) })
    await act(async () => { fireEvent.click(button) })
    expect(getUserMedia).toHaveBeenCalledTimes(1)
  })

  it('releases the microphone and reports when the recorder cannot start', async () => {
    vi.stubGlobal('MediaRecorder', class { constructor() { throw new Error('nope') } })
    await record()
    expect(track.stop).toHaveBeenCalled()
    expect(screen.getByRole('status').textContent).toBe('could not start recording')
    expect(screen.getByRole('button', { name: 'record a voice message' })).toBeTruthy()
  })

  it('on a locked refusal shows the prompt, then sends the same clip after unlocking', async () => {
    fetchMock.mockResolvedValueOnce(new Response(
      JSON.stringify({ detail: 'the terminal is locked', locked: true }), { status: 403 }))
    await record()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'stop recording and send' })) })
    expect(await screen.findByLabelText('terminal password')).toBeTruthy()
    expect(screen.getByRole('status').textContent).toContain('Locked')
    expect(lockLib.hasToken()).toBe(false)
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ token: 'tk', expires_in: 600 }), { status: 200 }))
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ text: 'run the tests', injected: true }), { status: 200 }))
    fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('sent: run the tests'))
    const resend = fetchMock.mock.calls[2]
    expect(resend[0]).toBe('/api/terminal/sessions/abc/voice?proof=1')
    expect(resend[1].headers['x-eyeball-terminal-unlock']).toBe('tk')
    lockLib.lock()
  })
})

describe('VoiceOff', () => {
  const help = 'https://example.test/transcribe#readme'
  const cases = [
    ['not_configured', 'Voice needs the transcribe service — set it up'],
    ['unreachable', 'transcribe is not running'],
    ['loading', 'transcribe is loading its model'],
    ['error', "transcribe reports a problem — see eyeball's log or run eyeball voice-setup"],
  ] as const
  for (const [status, label] of cases) {
    it(`says why for ${status}`, () => {
      render(<VoiceOff status={status} help={help} />)
      const mic = screen.getByRole('button', { name: 'voice unavailable' }) as HTMLButtonElement
      expect(mic.disabled).toBe(true)
      expect(mic.title).toBe(label.replace(/ — set it up$/, ''))
      expect(screen.getByRole('status').textContent).toContain(label.replace(/ — set it up$/, ''))
      const link = screen.getByRole('link')
      expect(link.getAttribute('href')).toBe(help)
      expect(link.getAttribute('target')).toBe('_blank')
      expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    })
  }
  it('names the exact not_configured wording', () => {
    render(<VoiceOff status="not_configured" help={help} />)
    expect(screen.getByRole('status').textContent).toBe('Voice needs the transcribe service — set it up')
  })
  it('shows no link without a help url', () => {
    render(<VoiceOff status="unreachable" />)
    expect(screen.queryByRole('link')).toBeNull()
  })
  it("shows the server's reason for an error", () => {
    const reason = "transcribe refused eyeball's token; run eyeball voice-setup"
    render(<VoiceOff status="error" help={help} reason={reason} />)
    const mic = screen.getByRole('button', { name: 'voice unavailable' }) as HTMLButtonElement
    expect(mic.title).toBe(reason)
    expect(screen.getByRole('status').textContent).toBe(`${reason} — install guide`)
  })
  it('ignores a reason for a status that has its own wording', () => {
    render(<VoiceOff status="loading" reason="something else" />)
    expect(screen.getByRole('status').textContent).toBe('transcribe is loading its model')
  })
  it('treats an unknown status as an error instead of throwing', () => {
    const status = 'something_new' as unknown as 'error'
    render(<VoiceOff status={status} help={help} />)
    expect(screen.getByRole('status').textContent)
      .toBe("transcribe reports a problem — see eyeball's log or run eyeball voice-setup — install guide")
    cleanup()
    render(<VoiceOff status={status} reason="transcribe could not load its model; see transcribe's log" />)
    expect(screen.getByRole('status').textContent).toBe("transcribe could not load its model; see transcribe's log")
  })
})
