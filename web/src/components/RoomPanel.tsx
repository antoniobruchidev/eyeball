import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../lib/api'
import { relativeTime } from '../lib/devices'
import { linkify, senderLabel, syncRoom } from '../lib/room'
import { canRecord, MAX_NOTE_MS, NOTE_TYPE } from '../lib/voiceNote'
import { formatElapsed } from '../lib/voice'
import type { RoomMessage } from '../types'

interface Props {
  isTester: boolean
  /** The window is open (not docked): only then does fetching mark anything read. */
  active: boolean
  /** Bumped by the dashboard on every `room` SSE event. */
  tick: number
  /** After the server has been told about a read, so the dock badge can follow. */
  onRead: () => void
}

const MAX_CHARS = 4000
const COUNTER_FROM = 3500
const NO_RECORD = "This browser can't record voice notes the phone can play."

function Body({ text }: { text: string }) {
  return (
    <p className="room-text">
      {linkify(text).map((part, i) => part.href
        ? <a key={i} href={part.href} target="_blank" rel="noopener noreferrer">{part.text}</a>
        : <span key={i}>{part.text}</span>)}
    </p>
  )
}

export function RoomPanel({ isTester, active, tick, onRead }: Props) {
  const [messages, setMessages] = useState<RoomMessage[]>([])
  const [loaded, setLoaded] = useState(false)
  const [revealed, setRevealed] = useState<Set<number>>(new Set())
  const [draft, setDraft] = useState('')
  const [secret, setSecret] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [recording, setRecording] = useState<{ startedAt: number } | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const cache = useRef<RoomMessage[]>([])
  const lastRead = useRef(0)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const unmounted = useRef(false)
  const starting = useRef(false)
  const busy = useRef(false)
  // What `busy` is waiting on, so a finished voice note can queue behind it.
  const inflight = useRef<Promise<void> | null>(null)
  const loadSeq = useRef(0)
  const [pending, setPending] = useState(false)
  const log = useRef<HTMLDivElement>(null)
  const recordable = canRecord({ MediaRecorder: typeof MediaRecorder === 'undefined' ? undefined : MediaRecorder })

  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e))

  const markRead = useCallback(() => {
    const newest = cache.current.at(-1)?.id ?? 0
    if (!active || document.visibilityState !== 'visible' || newest <= lastRead.current) return
    lastRead.current = newest
    api.markRoomRead(newest).then(onRead, () => { lastRead.current = 0 })
  }, [active, onRead])

  const load = useCallback(async () => {
    // A slower, earlier response must not overwrite a newer merge.
    const seq = ++loadSeq.current
    try {
      const next = await syncRoom(cache.current, api.fetchRoom)
      if (unmounted.current || seq !== loadSeq.current) return
      cache.current = next
      setMessages(next)
      setLoaded(true)
      markRead()
    } catch { /* the next room event retries; what is on screen stays */ }
  }, [markRead])

  useEffect(() => { void load() }, [load, tick])

  // Opening the window, or returning to the tab, is what reads the backlog.
  useEffect(() => {
    markRead()
    document.addEventListener('visibilitychange', markRead)
    return () => document.removeEventListener('visibilitychange', markRead)
  }, [markRead])

  useEffect(() => {
    const el = log.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages])

  const release = () => {
    stream.current?.getTracks().forEach(track => track.stop())
    stream.current = null
  }

  useEffect(() => {
    unmounted.current = false
    return () => {
      unmounted.current = true
      recorder.current = null
      release()
    }
  }, [])

  async function send() {
    const body = draft.trim()
    if (!body || busy.current) return
    busy.current = true
    setPending(true)
    setError(null)
    let done!: () => void
    inflight.current = new Promise<void>(resolve => { done = resolve })
    try {
      await api.sendRoomMessage(body, secret)
      setDraft('')
      setSecret(false)
      void load()
    } catch (e) { fail(e) } finally {
      busy.current = false
      inflight.current = null
      done()
      if (!unmounted.current) setPending(false)
    }
  }

  async function uploadNote(note: Blob, duration: number, asSecret: boolean) {
    // A text send may still be in flight: the note waits its turn rather
    // than being dropped, since a recording cannot be made again.
    while (busy.current && inflight.current) await inflight.current
    busy.current = true
    setPending(true)
    let done!: () => void
    inflight.current = new Promise<void>(resolve => { done = resolve })
    try {
      await api.sendRoomVoice(note, Math.min(duration, MAX_NOTE_MS), asSecret)
      setSecret(false)
      void load()
    } catch (e) { fail(e) } finally {
      busy.current = false
      inflight.current = null
      done()
      if (!unmounted.current) setPending(false)
    }
  }

  async function startRecording() {
    // getUserMedia can sit on a permission prompt: without this guard a
    // second click opens a second stream and the first is never stopped.
    if (starting.current || recorder.current || busy.current) return
    setError(null)
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Recording needs a secure (https) page.')
      return
    }
    starting.current = true
    setPending(true)
    let media: MediaStream
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      starting.current = false
      if (!unmounted.current) { setPending(false); setError('microphone permission was refused') }
      return
    }
    starting.current = false
    if (!unmounted.current) setPending(false)
    if (unmounted.current || recorder.current) { media.getTracks().forEach(t => t.stop()); return }
    stream.current = media
    const chunks: Blob[] = []
    const startedAt = Date.now()
    const asSecret = secret
    try {
      const rec = new MediaRecorder(media, { mimeType: NOTE_TYPE })
      rec.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data) }
      rec.onerror = () => {
        release()
        recorder.current = null
        if (!unmounted.current) { setRecording(null); setError('recording failed') }
      }
      rec.onstop = () => {
        release()
        if (unmounted.current) return
        void uploadNote(new Blob(chunks, { type: NOTE_TYPE }), Date.now() - startedAt, asSecret)
      }
      rec.start()
      recorder.current = rec
    } catch {
      release()
      setError('could not start recording')
      return
    }
    setNow(startedAt)
    setRecording({ startedAt })
  }

  const stopRecording = useCallback(() => {
    const rec = recorder.current
    recorder.current = null
    setRecording(null)
    rec?.stop()
  }, [])

  useEffect(() => {
    if (!recording) return
    const timer = setInterval(() => {
      const t = Date.now()
      setNow(t)
      if (t - recording.startedAt >= MAX_NOTE_MS) stopRecording()
    }, 250)
    return () => clearInterval(timer)
  }, [recording, stopRecording])

  function remove(m: RoomMessage) {
    if (!window.confirm('Delete this message for everyone?')) return
    setError(null)
    api.deleteRoomMessage(m.id).then(() => load(), fail)
  }

  function clear() {
    if (!window.confirm('Clear every message and voice note?')) return
    setError(null)
    api.clearRoom().then(() => load(), fail)
  }

  const canDelete = (m: RoomMessage) => m.mine || !isTester

  return (
    <div className="room">
      {!isTester && (
        <div className="room-bar">
          <button type="button" onClick={clear}>Clear room</button>
        </div>
      )}
      <div className="room-log" ref={log}>
        {loaded && messages.length === 0 && <p className="modal-note">No messages yet.</p>}
        {messages.map(m => {
          const hidden = m.secret && !m.deleted && !revealed.has(m.id)
          return (
            <div key={m.id} className={'room-msg' + (m.mine ? ' room-msg--mine' : '')}>
              <div className="room-meta">
                <strong>{senderLabel(m, isTester)}</strong>
                <span>{relativeTime(m.created_at)}</span>
                {!m.deleted && canDelete(m) && (
                  <button type="button" className="room-delete" onClick={() => remove(m)}>
                    Delete for everyone
                  </button>
                )}
              </div>
              {m.deleted ? (
                <p className="room-text room-deleted">Deleted</p>
              ) : (
                <div className={hidden ? 'room-secret room-blur' : 'room-secret'}>
                  {hidden && (
                    <button type="button" className="room-reveal"
                      onClick={() => setRevealed(prev => new Set(prev).add(m.id))}>
                      Secret, tap to show
                    </button>
                  )}
                  {/* A hidden secret renders no audio element and no text: the
                      blur is a courtesy, and nothing here should depend on it. */}
                  {!hidden && m.audio && (
                    <div className="room-voice">
                      <audio controls preload="none" src={`/api/room/messages/${m.id}/audio`} />
                      {m.duration_ms != null && <span>{formatElapsed(m.duration_ms)}</span>}
                    </div>
                  )}
                  {(!m.audio || hidden) && <Body text={hidden ? '••••••••' : m.body ?? ''} />}
                </div>
              )}
            </div>
          )
        })}
      </div>
      {error && <p className="modal-error">{error}</p>}
      <div className="room-composer">
        <textarea
          aria-label="Message" rows={2} value={draft} maxLength={MAX_CHARS}
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() }
          }}
        />
        <div className="room-actions">
          <label>
            <input type="checkbox" checked={secret} onChange={e => setSecret(e.target.checked)} /> Secret
          </label>
          {draft.length > COUNTER_FROM && (
            <span className="room-counter">{draft.length}/{MAX_CHARS}</span>
          )}
          <button
            type="button"
            className={recording ? 'is-recording' : undefined}
            disabled={!recordable || (pending && !recording)}
            title={recordable ? undefined : NO_RECORD}
            onClick={recording ? stopRecording : () => { void startRecording() }}
          >
            {recording ? `Stop ${formatElapsed(now - recording.startedAt)}` : 'Record'}
          </button>
          <button type="button" onClick={() => { void send() }} disabled={!draft.trim() || pending}>Send</button>
        </div>
      </div>
    </div>
  )
}
