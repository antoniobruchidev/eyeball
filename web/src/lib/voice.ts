import { isLockedResponse, lock, LockedError, unlockHeaders } from './terminalLock'

/** Talking to Claude instead of typing on a phone: the clip goes to the
 * server, which has the local transcribe service turn it into text and
 * pastes that into the terminal session (see docs/voice-input.md). */

export const MAX_RECORDING_MS = 5 * 60 * 1000

export interface VoiceResult {
  text: string
  injected: boolean
}

export class VoiceError extends Error {
  /** What was heard, when the server transcribed it but could not send it. */
  readonly transcript: string | null
  constructor(message: string, transcript: string | null) {
    super(message)
    this.transcript = transcript
  }
}

export async function sendVoice(sessionId: string, clip: Blob): Promise<VoiceResult> {
  // `proof`: only into a Claude that reports its questions, as the words end with Enter.
  const response = await fetch(`/api/terminal/sessions/${sessionId}/voice?proof=1`, {
    method: 'POST',
    headers: {
      'x-eyeball-dashboard': '1',
      ...unlockHeaders(),
      'content-type': clip.type || 'application/octet-stream',
    },
    body: clip,
  })
  const body = await response.json().catch(() => ({ detail: response.statusText }))
  if (!response.ok) {
    if (isLockedResponse(body)) { lock(); throw new LockedError(body.detail) }
    throw new VoiceError(body.detail ?? 'voice input failed', typeof body.text === 'string' ? body.text : null)
  }
  return body as VoiceResult
}

export interface RecordingEnvironment {
  isSecureContext: boolean
  navigator: { mediaDevices?: { getUserMedia?: unknown } }
  MediaRecorder?: unknown
}

/** Why recording cannot work here, or null. Browsers expose the microphone
 * only to secure origins: https, or localhost. */
export function voiceBlocker(env: RecordingEnvironment): string | null {
  if (!env.isSecureContext) return 'voice needs HTTPS — see README'
  if (!env.navigator.mediaDevices?.getUserMedia || !env.MediaRecorder) {
    return 'this browser cannot record audio'
  }
  return null
}

export function formatElapsed(ms: number): string {
  const seconds = Math.floor(ms / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}
