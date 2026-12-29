import { useCallback, useEffect, useRef, useState } from 'react'
import type { VoiceStatus } from '../types'
import { speak } from '../lib/chatApi'
import { LockedError } from '../lib/terminalLock'
import { UnlockPrompt } from './UnlockPrompt'
import { formatElapsed, MAX_RECORDING_MS, sendVoice, VoiceError, voiceBlocker } from '../lib/voice'

type Phase =
  | { kind: 'idle' }
  | { kind: 'starting' }
  | { kind: 'recording'; startedAt: number }
  | { kind: 'sending' }
  | { kind: 'done'; message: string }
  | { kind: 'error'; message: string }
  /** The server wanted an unlock; the clip waits to be sent after it. */
  | { kind: 'locked'; clip: Blob; target: string }

/** Tap to record, tap again to send. The server transcribes the clip and
 * types it into the session that was active when recording STARTED, so
 * switching tabs while talking cannot redirect the words. With `onText` the
 * session is a chat, and its words are handed on instead of sent. */
export function VoiceButton({ sessionId, onText, onBusy, onKeep, onLost, locked = false, onLockedClip, onUnlocked }: {
  sessionId: string | null
  /** This and the three below are for a chat. They are called also after this has gone, as with a lock or the end of the
   * chat: a recording still under way then is ended and its words are fetched all the same. See `Speech`. */
  onText?: (text: string) => void
  onBusy?: (busy: boolean) => void
  /** The clip was refused because the device is locked. */
  onKeep?: (clip: Blob) => void
  /** Why there are no words, once this cannot say so itself any more. */
  onLost?: (why: string) => void
  /** The panel is locked: the button hides unless it holds a clip or a recording. */
  locked?: boolean
  /** Told when a clip is waiting on an unlock, so the panel keeps this
   * mounted (a locked refusal drops the token) and leaves the prompt to it. */
  onLockedClip?: (waiting: boolean) => void
  /** After the prompt here unlocked the terminal. */
  onUnlocked?: () => void
}) {
  const [phase, setPhase] = useState<Phase>({ kind: 'idle' })
  const [now, setNow] = useState(() => Date.now())
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const unmounted = useRef(false)
  const blocker = voiceBlocker({
    isSecureContext: window.isSecureContext,
    navigator,
    MediaRecorder: typeof MediaRecorder === 'undefined' ? undefined : MediaRecorder,
  })

  const release = () => {
    stream.current?.getTracks().forEach(track => track.stop())
    stream.current = null
  }

  const chat = useRef({ onText, onBusy, onKeep, onLost })
  chat.current = { onText, onBusy, onKeep, onLost }
  const fetchWords = useCallback(async (clip: Blob, target: string) => {
    const say = (kind: 'done' | 'error', message: string) => {
      if (unmounted.current) chat.current.onLost?.(message)
      else setPhase({ kind, message })
    }
    try {
      const text = (await speak(target, clip)).trim()
      if (text) {
        chat.current.onText?.(text)
        setPhase({ kind: 'idle' })
      } else {
        say('done', 'nothing heard')
      }
    } catch (e) {
      if (e instanceof LockedError) {
        chat.current.onKeep?.(clip)
        setPhase({ kind: 'idle' })
      } else {
        say('error', e instanceof Error ? e.message : 'voice input failed')
      }
    }
    chat.current.onBusy?.(false)
  }, [])
  const send = useCallback(async (clip: Blob, target: string) => {
    if (chat.current.onText) return fetchWords(clip, target)
    try {
      const result = await sendVoice(target, clip)
      if (!unmounted.current) {
        setPhase({ kind: 'done', message: result.injected ? `sent: ${result.text}` : 'nothing heard' })
      }
    } catch (e) {
      if (unmounted.current) return
      if (e instanceof LockedError) {
        setPhase({ kind: 'locked', clip, target })
        return
      }
      const message = e instanceof VoiceError && e.transcript
        ? `${e.message} — you said: ${e.transcript}`
        : e instanceof Error ? e.message : 'voice input failed'
      setPhase({ kind: 'error', message })
    }
  }, [fetchWords])

  const start = async () => {
    if (!sessionId) return
    const target = sessionId
    setPhase({ kind: 'starting' })
    chat.current.onBusy?.(true)
    let media: MediaStream
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      chat.current.onBusy?.(false)
      if (!unmounted.current) setPhase({ kind: 'error', message: 'microphone permission was refused' })
      return
    }
    if (unmounted.current) {
      // The permission prompt outlived the window: nobody is left to stop it.
      media.getTracks().forEach(track => track.stop())
      chat.current.onBusy?.(false)
      return
    }
    stream.current = media
    const chunks: Blob[] = []
    let rec: MediaRecorder
    try {
      rec = new MediaRecorder(media)
      rec.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data) }
      rec.onstop = () => {
        // Stopping the tracks is what turns off the phone's recording indicator.
        release()
        if (unmounted.current && !chat.current.onText) return
        void send(new Blob(chunks, { type: rec.mimeType }), target)
      }
      rec.start()
    } catch {
      release()
      chat.current.onBusy?.(false)
      setPhase({ kind: 'error', message: 'could not start recording' })
      return
    }
    recorder.current = rec
    const startedAt = Date.now()
    setNow(startedAt)
    setPhase({ kind: 'recording', startedAt })
  }

  const stop = useCallback(() => {
    const rec = recorder.current
    recorder.current = null
    setPhase({ kind: 'sending' })
    rec?.stop()
  }, [])

  useEffect(() => {
    if (phase.kind !== 'recording') return
    const timer = setInterval(() => {
      const t = Date.now()
      setNow(t)
      if (t - phase.startedAt >= MAX_RECORDING_MS) stop()
    }, 250)
    return () => clearInterval(timer)
  }, [phase, stop])

  useEffect(() => {
    if (phase.kind !== 'done') return
    const timer = setTimeout(() => setPhase({ kind: 'idle' }), 4000)
    return () => clearTimeout(timer)
  }, [phase])

  const waiting = phase.kind === 'locked'
  const reportRef = useRef(onLockedClip)
  reportRef.current = onLockedClip
  useEffect(() => {
    reportRef.current?.(waiting)
  }, [waiting])
  useEffect(() => () => reportRef.current?.(false), [])

  useEffect(() => {
    unmounted.current = false
    return () => {
      unmounted.current = true
      if (chat.current.onText) recorder.current?.stop()
      recorder.current = null
      release()
    }
  }, [])

  if (blocker) {
    return <button className="terminal-tab terminal-mic" disabled title={blocker} aria-label="voice unavailable">🎤</button>
  }
  const recording = phase.kind === 'recording'
  const off = phase.kind === 'sending' || phase.kind === 'starting' || (!recording && !sessionId)
  if (locked && (phase.kind === 'idle' || phase.kind === 'done' || phase.kind === 'error')) return null
  return (
    <>
      <button
        className={recording ? 'terminal-tab terminal-mic is-recording' : 'terminal-tab terminal-mic'}
        // In a chat it keeps the focus, or the next letter typed would be one of the dashboard's shortcuts.
        disabled={off && !onText} aria-disabled={(off && Boolean(onText)) || undefined}
        aria-label={!recording ? 'record a voice message' : onText ? 'stop recording' : 'stop recording and send'}
        onClick={off ? undefined : recording ? stop : () => { void start() }}
      >
        {recording ? `■ ${formatElapsed(now - phase.startedAt)}` : phase.kind === 'sending' ? '…' : '🎤'}
      </button>
      {phase.kind === 'locked' && (
        <span role="status" className="terminal-voice-status is-error">
          Locked, so nothing was sent. Unlock to send what you recorded.
          <UnlockPrompt onUnlocked={() => {
            const { clip, target } = phase
            setPhase({ kind: 'sending' })
            onUnlocked?.()
            void send(clip, target)
          }} />
        </span>
      )}
      {(phase.kind === 'done' || phase.kind === 'error') && (
        <span role="status" aria-live="polite" className={`terminal-voice-status is-${phase.kind}`}>
          {phase.message}
        </span>
      )}
    </>
  )
}

const VOICE_OFF: Record<Exclude<VoiceStatus, 'ready'>, { text: string; link: string }> = {
  not_configured: { text: 'Voice needs the transcribe service — ', link: 'set it up' },
  unreachable: { text: 'transcribe is not running — ', link: 'install guide' },
  loading: { text: 'transcribe is loading its model — ', link: 'install guide' },
  // `error` has several causes; the server's `voice_reason` names the real one.
  error: { text: "transcribe reports a problem — see eyeball's log or run eyeball voice-setup — ", link: 'install guide' },
}

/** Voice is configured on the server but not usable: a disabled mic that says why.
 * `reason` is the server's `voice_reason`, sent with `error`. */
export function VoiceOff({ status, help, reason }: {
  status: Exclude<VoiceStatus, 'ready'>
  help?: string
  reason?: string
}) {
  // A status this build does not know is shown as an error, never a crash.
  const known = Object.prototype.hasOwnProperty.call(VOICE_OFF, status)
  const entry = VOICE_OFF[known ? status : 'error']
  const isError = !known || status === 'error'
  const text = isError && reason ? `${reason} — ` : entry.text
  const message = text.replace(/ — $/, '')
  return (
    <>
      <button className="terminal-tab terminal-mic" disabled title={message} aria-label="voice unavailable">🎤</button>
      <span role="status" className="terminal-voice-status is-error">
        {help ? text : message}
        {help && <a href={help} target="_blank" rel="noopener noreferrer">{entry.link}</a>}
      </span>
    </>
  )
}
