import { copyOnClick, writeClipboard } from '../lib/clipboard'
import { attachOsc52Copy } from '../lib/osc52'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import {
  closeSession, debounce, decodeDown, encodeResize, listSessions,
  openSession, openSocket, RefusedError, sendIfOpen, ticketFor,
} from '../lib/terminal'
import { TERMINAL_CLASS } from '../lib/hotkeys'
import { VoiceButton, VoiceOff } from './VoiceButton'
import { UnlockPrompt } from './UnlockPrompt'
import { hasToken, lock, LOCKED_CLOSE_CODE, LockedError, subscribe } from '../lib/terminalLock'
import { finishedMarker, newHandoffTabs, tabBadge, tabLabel, visibleTabs } from '../lib/terminalTabs'
import type { TerminalSession, VoiceStatus } from '../types'

const PHONE_WIDTH = 700
// A program's copy this soon after a click or key in the terminal is the
// viewer's own; any other (a replay on attach, another viewer's) is not.
const OWN_COPY_MS = 10_000

/** How long to wait before each try to come back; the last one goes on. */
const RETRY_SECONDS = [1, 2, 5]
/** A request without an answer for so long has failed. */
const ANSWER_MS = 15_000
/** More than the minute to which a browser slows the timers of a hidden page. */
const SLEPT_MS = 90_000

function inTime<T>(answer: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  const late = new Promise<never>((_, fail) => { timer = setTimeout(() => fail(new Error('no answer')), ANSWER_MS) })
  return Promise.race([answer, late]).finally(() => clearTimeout(timer))
}

export function TerminalPanel({
  fontSize, voice = false, voiceStatus, voiceHelp, voiceReason, terminalLock = 'none', refreshTick, onActiveChange,
  show, onShown,
}: {
  fontSize: number
  voice?: boolean
  /** `/api/config.voice_status`/`voice_help`/`voice_reason`: when voice is off, the mic says why. */
  voiceStatus?: VoiceStatus
  voiceHelp?: string
  voiceReason?: string
  /** `/api/config.terminal_lock`: whether this client must unlock first. */
  terminalLock?: 'none' | 'required' | 'no_password'
  /** Bumped by the app whenever the server says a tab or a handoff changed;
   * each bump re-reads the listing. Additive to the refreshes the panel
   * does on mount and after its own open/close. */
  refreshTick: number
  /** Told the tab being viewed. */
  onActiveChange?: (id: string | null) => void
  /** A tab to switch to, which the listing here may not have yet. */
  show?: string | null
  /** Told once `show` is the tab viewed. */
  onShown?: () => void
}) {
  // A remote owner types the terminal password before anything here may
  // reach the server; the token lives in terminalLock's memory, so this
  // re-renders when it is dropped (hidden page, 4002, a locked refusal).
  const holdsToken = useSyncExternalStore(subscribe, hasToken)
  const gated = terminalLock !== 'none'
  const unlocked = !gated || holdsToken
  const unlockedRef = useRef(unlocked)
  unlockedRef.current = unlocked
  // The first listing/open ran; later unlocks reattach instead.
  const [booted, setBooted] = useState(false)
  // A voice clip refused as locked waits inside VoiceButton, which then owns the prompt.
  const [voiceWaiting, setVoiceWaiting] = useState(false)
  const [sessions, setSessions] = useState<TerminalSession[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  // A phone feature: rotating the device across the width threshold must
  // reflow the key bar without waiting for some unrelated
  // re-render to happen to notice — read live via a resize listener below,
  // not once at render.
  const [phone, setPhone] = useState(() => window.innerWidth < PHONE_WIDTH)
  // Set only on a 1013 close — the server evicting THIS viewer for falling
  // behind. The session itself is still running; this is not "the shell
  // exited" and must not be worded like it. Cleared as soon as a fresh
  // attach starts, whether from the Reattach button or a tab switch.
  const [evicted, setEvicted] = useState(false)
  // The connection dropped while the session goes on: shown until it is back.
  const [dropped, setDropped] = useState(false)
  // The try that is due, so that it can be made at once.
  const retryRef = useRef<{ timer: ReturnType<typeof setTimeout>; now: () => void } | null>(null)
  const triesRef = useRef(0)
  const comeBackRef = useRef<(id: string) => void>(() => {})
  const notAttachedRef = useRef<(id: string, e: unknown) => void>(() => {})
  // What a program copied and the browser refused to: behind a Copy button,
  // whose click the browser does accept.
  const [uncopied, setUncopied] = useState<{ text: string; failed: boolean } | null>(null)
  const lastInputRef = useRef(-Infinity)
  // Guards the + button against a double tap opening two real shells
  // before the first openSession() round-trip returns — there is a hard
  // cap of 10 sessions per repo (MAX_SESSIONS), so accidental creates
  // waste slots. Cleared in a finally so a failed create does not leave
  // it stuck.
  const [creating, setCreating] = useState(false)
  // Mirrors of state that async continuations (socket handlers, xterm's
  // keystroke callback, a listing that resolves late) must read as it is
  // NOW rather than as it was when they were created.
  const sessionsRef = useRef<TerminalSession[]>([])
  const activeIdRef = useRef<string | null>(null)
  // Set by the exit frame of the current attach; reset at the start of the
  // next one. Together with the listing's own `exited` it is what keeps a
  // finished tab read-only.
  const exitFrameRef = useRef(false)
  // Discards a listing that was overtaken by a later one.
  const listSeq = useRef(0)
  const handledTick = useRef(refreshTick)
  const activeTabRef = useRef<HTMLButtonElement | null>(null)

  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  // Bumped and captured at the synchronous start of every attach() call.
  // termRef.current !== term (compared against the Terminal instance) only
  // catches unmount/replacement — while the panel stays open every
  // attach() closes over the SAME Terminal, so it can never tell two
  // overlapping attach() calls apart (tab A clicked, then tab B before A's
  // ticketFor round-trip resolves — routine on the mobile/tunnel path this
  // feature exists for). The sequence number is what actually identifies
  // "am I still the current attach", checked after every await and at the
  // top of every socket handler; the termRef check stays alongside it for
  // the case the counter does not cover.
  const attachSeq = useRef(0)

  // The one place a fresh listing is adopted. A tab missing from it (evicted
  // for a newer one, closed elsewhere) leaves the bar, and if it was the
  // active one the view moves to the last visible tab or to none. A tab that
  // is still listed stays active even when it is no longer drawn (a plain
  // shell that just exited keeps its last words on screen). New handoff tabs
  // take focus: the owner is being asked for something.
  const adopt = useCallback((fresh: TerminalSession[], focusNew = false) => {
    const fresher = newHandoffTabs(sessionsRef.current, fresh)
    sessionsRef.current = fresh
    setSessions(fresh)
    setActiveId(current => {
      if (focusNew && fresher.length > 0) return fresher[fresher.length - 1].id
      if (current && fresh.some(s => s.id === current)) return current
      const visible = visibleTabs(fresh)
      return visible.length > 0 ? visible[visible.length - 1].id : null
    })
  }, [])

  const refresh = useCallback(async (focusNew = false) => {
    listSeq.current += 1
    const seq = listSeq.current
    const fresh = await listSessions()
    if (seq !== listSeq.current) return
    adopt(fresh, focusNew)
  }, [adopt])

  const isFinished = () =>
    exitFrameRef.current
    || sessionsRef.current.find(s => s.id === activeIdRef.current)?.exited === true

  const forgetRetry = () => {
    clearTimeout(retryRef.current?.timer)
    retryRef.current = null
  }

  const attach = useCallback(async (id: string) => {
    attachSeq.current += 1
    const seq = attachSeq.current
    // Closed synchronously, before any await: a superseded attach must
    // never be the one left holding a socket that no cleanup will reach.
    socketRef.current?.close()
    const term = termRef.current
    if (!term) return
    term.reset()
    forgetRetry()
    setEvicted(false)
    exitFrameRef.current = false
    // Local to this attach, not a ref: every call opens a fresh socket
    // with its own handlers, and closing over a fresh flag means an old
    // attach's late events can never mark a new attach's session exited.
    let exited = false
    // Fetched here rather than kept around: a ticket is single-use and
    // expires in ten seconds, which is the whole reason it is safe to put
    // in a URL.
    const ticket = await ticketFor(id)
    // Superseded while the ticket round-trip was in flight (a later click
    // bumped attachSeq) — no socket exists yet for this attach, so there
    // is nothing to close, just nothing left to do.
    if (seq !== attachSeq.current || termRef.current !== term) return
    if (!unlockedRef.current) return
    // openSocket, never `new WebSocket(wsUrl(...))` — it is the one place
    // that sets binaryType to 'arraybuffer'. A raw socket defaults to
    // 'blob' and decodeDown silently returns `{kind:'ignored'}` for every
    // frame: a terminal that renders nothing, with no error anywhere.
    const socket = openSocket(ticket)
    socketRef.current = socket
    // One that never opens has no close to tell of it, for minutes.
    const opening = setTimeout(() => {
      if (seq !== attachSeq.current || socket.readyState !== WebSocket.CONNECTING) return
      attachSeq.current += 1
      socket.close()
      comeBackRef.current(id)
    }, ANSWER_MS)
    socket.onopen = () => {
      clearTimeout(opening)
      // Superseded between opening and this event firing — close rather
      // than merely return, since nothing else will close this socket now
      // that socketRef.current has already moved on to a newer one.
      if (seq !== attachSeq.current || termRef.current !== term) { socket.close(); return }
      setDropped(false)
      fitRef.current?.fit()
      sendIfOpen(socket, encodeResize(term.cols, term.rows))
    }
    socket.onmessage = event => {
      if (seq !== attachSeq.current) { socket.close(); return }
      if (termRef.current !== term) return
      triesRef.current = 0
      const frame = decodeDown(event)
      if (frame.kind === 'bytes') term.write(new Uint8Array(frame.data))
      else if (frame.kind === 'exit') {
        exited = true
        exitFrameRef.current = true
        // Guarded like every other async continuation here: this can
        // resolve after unmount or after a newer attach() has superseded
        // it, and a stale session list must not overwrite a fresher one.
        // The final line waits for the listing: a handoff's outcome
        // (finished, cancelled, closed) is only known there. Printed from
        // this one frame, so once per attach however often the tab is shown.
        const status = frame.status
        listSessions()
          .then(list => {
            if (seq !== attachSeq.current) return
            const mine = list.find(s => s.id === id)
            term.write(`\r\n${mine?.handoff ? finishedMarker(mine) : `[session exited with status ${status ?? '?'}]`}\r\n`)
            adopt(list)
          })
          .catch(() => {
            if (seq === attachSeq.current) term.write(`\r\n[session exited with status ${status ?? '?'}]\r\n`)
          })
      }
    }
    // An error is always followed by a close, which says what comes next.
    socket.onerror = () => {
      if (seq !== attachSeq.current) socket.close()
    }
    socket.onclose = event => {
      clearTimeout(opening)
      // A stale handler from an attach this component has already moved
      // on from — either a newer attach() (the sequence number) or the
      // panel unmounting (termRef, which the counter does not cover). The
      // socket is already closing/closed by the time onclose fires either
      // way, so there is nothing left to close here.
      if (seq !== attachSeq.current) return
      if (termRef.current !== term) return
      if (exited) return // already reported via the exit frame
      if (event.code === LOCKED_CLOSE_CODE) {
        // The unlock ended; the session keeps running. Dropping the token
        // is what brings the prompt up (and a later unlock reattaches).
        lock()
      } else if (event.code === 1013) {
        // This viewer fell behind the session's output and the server
        // evicted it to protect the pty from an unbounded backlog. The
        // session is still alive and reattachable — say so, and offer the
        // reattach rather than presenting this as the shell exiting.
        setEvicted(true)
      } else {
        comeBackRef.current(id)
      }
    }
  }, [adopt])

  // A computer that slept, another network, a server away for a moment: the
  // session goes on, so the window goes back to it. Without this a tab that
  // had waited long looked alive and took no key.
  comeBackRef.current = id => {
    forgetRetry()
    let mine = attachSeq.current
    const isCurrent = () => mine === attachSeq.current && termRef.current !== null
    const go = async () => {
      if (!isCurrent()) return  // and the retry that is due is another's
      forgetRetry()
      try {
        const list = await inTime(listSessions())
        if (!isCurrent()) return
        if (!list.some(s => s.id === id)) {
          termRef.current?.write('\r\n[this session is over]\r\n')
          setDropped(false)
          adopt(list)
          return
        }
        mine += 1  // the attach takes the next number
        await inTime(attach(id))
      } catch (e) {
        if (isCurrent()) notAttachedRef.current(id, e)
      }
    }
    setDropped(true)
    const seconds = RETRY_SECONDS[Math.min(triesRef.current, RETRY_SECONDS.length - 1)]
    triesRef.current += 1
    retryRef.current = { timer: setTimeout(() => void go(), seconds * 1000), now: () => void go() }
  }

  /** What follows when a tab could not be attached, for whatever reason it was tried. */
  notAttachedRef.current = (id, e) => {
    if (e instanceof LockedError) {
      lock()
    } else if (e instanceof RefusedError) {
      setDropped(false)
      setError(e.message)
    } else {
      attachSeq.current += 1  // an answer that comes late after all is not used
      comeBackRef.current(id)
    }
  }
  const attachOrRetry = useCallback((id: string) => {
    const mine = attachSeq.current + 1  // as the attach takes it
    inTime(attach(id)).catch(e => { if (mine === attachSeq.current) notAttachedRef.current(id, e) })
  }, [attach])

  // A computer that slept may not hear for minutes that its connection is
  // gone, and the tab takes no key meanwhile. A clock that jumped tells.
  useEffect(() => {
    let seen = Date.now()
    const timer = setInterval(() => {
      const slept = Date.now() - seen > SLEPT_MS
      seen = Date.now()
      const id = activeIdRef.current
      if (!slept || !id || !socketRef.current || isFinished() || !unlockedRef.current) return
      attachSeq.current += 1  // its close is no news then
      socketRef.current.close()
      socketRef.current = null
      comeBackRef.current(id)
      retryRef.current?.now()
    }, SLEPT_MS / 9)
    return () => clearInterval(timer)
  }, [])

  useEffect(() => {
    const now = () => { if (!document.hidden) retryRef.current?.now() }
    window.addEventListener('online', now)
    document.addEventListener('visibilitychange', now)
    return () => {
      window.removeEventListener('online', now)
      document.removeEventListener('visibilitychange', now)
      forgetRetry()
    }
  }, [])

  // One terminal instance for the panel, reused across sessions: xterm
  // owns a canvas and a hidden textarea, and rebuilding it per tab would
  // steal focus and drop keystrokes mid-command.
  useEffect(() => {
    if (!hostRef.current || termRef.current) return
    const term = new Terminal({
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize,
      theme: { background: '#12141a' },
      scrollback: 5000,
      // While a program has the mouse, Shift+drag selects anyway, but not on
      // a Mac: there it is Option+drag, and only with this.
      macOptionClickForcesSelection: true,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    attachOsc52Copy(
      term,
      text => writeClipboard(text).then(() => setUncopied(null)),
      text => {
        if (performance.now() - lastInputRef.current > OWN_COPY_MS) return
        setUncopied({ text, failed: false })
      },
    )
    term.open(hostRef.current)
    fit.fit()
    // A finished tab is a record, not a shell: typing into it would reach
    // nothing, and must not be buffered or sent on a socket still closing.
    term.onData(data => {
      if (isFinished() || !unlockedRef.current) return
      sendIfOpen(socketRef.current, new TextEncoder().encode(data))
    })
    termRef.current = term
    fitRef.current = fit
    return () => {
      attachSeq.current += 1  // a ticket still on its way opens nothing
      socketRef.current?.close()
      term.dispose()
      termRef.current = null
      fitRef.current = null
    }
    // Mount-only: rebuilding xterm on a font change would drop the session
    // on screen. The effect below applies `fontSize` to the live instance.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const onResize = () => setPhone(window.innerWidth < PHONE_WIDTH)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(() => {
    // Same idiom as ServicesStrip's log-refresh effect: a slow first run
    // that resolves after the panel was closed and reopened (or after a
    // second run already started) would otherwise stomp fresher
    // sessions/activeId state with what it fetched a beat too late.
    if (!unlocked || booted) return
    let cancelled = false
    listSessions()
      .then(async existing => {
        if (cancelled) return
        sessionsRef.current = existing
        setSessions(existing)
        const live = existing.filter(s => !s.exited)
        // A handoff still waiting for its Enter is why the window may have
        // just opened: it comes first, whatever shell was made after it.
        const waiting = live.filter(s => s.handoff?.state === 'waiting')
        const pick = waiting.length > 0 ? waiting[waiting.length - 1] : live[live.length - 1]
        const target = pick ?? await openSession()
        if (cancelled) return
        if (live.length === 0) {
          sessionsRef.current = [...sessionsRef.current, target]
          setSessions(sessionsRef.current)
        }
        setActiveId(target.id)
        setBooted(true)
      })
      .catch(e => {
        if (cancelled) return
        // A tab asked for waits for the unlock, but not for a listing that failed.
        if (e instanceof LockedError) {
          lock()
        } else {
          setError(e instanceof Error ? e.message : 'could not open a terminal')
          onShown?.()
        }
      })
    return () => { cancelled = true }
  }, [unlocked, booted, onShown])

  // The app saw the server's set of tabs or a handoff change.
  useEffect(() => {
    if (handledTick.current === refreshTick) return
    handledTick.current = refreshTick
    refresh(true).catch(() => {})
  }, [refreshTick, refresh])

  // Only once booted, or the first listing would pick another tab after this.
  useEffect(() => {
    if (!show || !booted || !unlocked) return
    refresh()
      .then(() => { setActiveId(show); onShown?.() })
      .catch(e => {
        if (e instanceof LockedError) {
          lock()  // the tab is shown after the unlock
        } else {
          setError(e instanceof Error ? e.message : 'could not list the terminals')
          onShown?.()
        }
      })
  }, [show, booted, unlocked, refresh, onShown])

  // An auto-focused handoff tab may sit beyond the strip's edge. Only when
  // the active tab changes, so a user scrolling the strip is left alone.
  useEffect(() => {
    activeTabRef.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [activeId])

  useEffect(() => {
    activeIdRef.current = activeId
    setUncopied(null)
    setDropped(false)
    if (activeId) attachOrRetry(activeId)
  }, [activeId, attachOrRetry])

  useEffect(() => { onActiveChange?.(activeId) }, [activeId, onActiveChange])

  // A local lock (hidden page, a locked refusal) must stop the terminal at
  // once, not wait for the server's 4002: close the socket and bump the
  // sequence so its onclose is treated as stale. An unlock, typed here or
  // anywhere else on the page, reattaches what was on screen; before the first
  // boot the effect above does the work.
  const wasUnlocked = useRef(unlocked)
  useEffect(() => {
    const before = wasUnlocked.current
    wasUnlocked.current = unlocked
    if (unlocked) {
      if (!before && booted && activeIdRef.current) attachOrRetry(activeIdRef.current)
      return
    }
    setUncopied(null)
    attachSeq.current += 1
    forgetRetry()
    setDropped(false)
    socketRef.current?.close()
    socketRef.current = null
  }, [unlocked, booted, attachOrRetry])

  // The window, not the browser, decides the terminal's size now: a
  // ResizeObserver on the host sees both a window resize and a browser
  // resize. The font change from scaling the window lands in the same fit,
  // so the pty is told the final cols/rows once rather than twice.
  useEffect(() => {
    const host = hostRef.current
    const term = termRef.current
    if (!host || !term) return
    const send = debounce((cols: number, rows: number) => {
      sendIfOpen(socketRef.current, encodeResize(cols, rows))
    }, 100)
    const refit = () => {
      // Docked windows stay mounted with display:none, which the observer
      // reports as a zero-size box. Fitting to that would shrink the live
      // pty under whatever is running in it.
      if (host.clientWidth === 0 || host.clientHeight === 0) return
      fitRef.current?.fit()
      send(term.cols, term.rows)
    }
    term.options.fontSize = fontSize
    refit()
    const observer = new ResizeObserver(refit)
    observer.observe(host)
    return () => {
      observer.disconnect()
      // Same as before: a pending debounce must not fire against a socket
      // that unmounting has already closed.
      send.cancel()
    }
  }, [fontSize])

  // The key bar and the voice button are hotkeys too: none of them may type
  // into a finished tab.
  const send = (data: string) => {
    if (isFinished() || !unlockedRef.current) return
    sendIfOpen(socketRef.current, new TextEncoder().encode(data))
  }
  const noteInput = () => { lastInputRef.current = performance.now() }
  const copyRefused = async () => {
    if (!uncopied) return
    const done = await copyOnClick(uncopied.text)
    setUncopied(current => current !== uncopied ? current : done ? null : { ...uncopied, failed: true })
    if (done) termRef.current?.focus()
  }
  const active = sessions.find(s => s.id === activeId)
  const activeFinished = active?.exited === true

  return (
    <section className={TERMINAL_CLASS}>
      <div className="terminal-bar">
      <div className="terminal-tabs">
        {visibleTabs(sessions).map(session => (
          <button
            key={session.id}
            ref={el => { if (session.id === activeId) activeTabRef.current = el }}
            className={session.id === activeId ? 'terminal-tab is-active' : 'terminal-tab'}
            onClick={() => setActiveId(session.id)}
          >
            <span className="terminal-tab-label">{tabLabel(session)}</span>
            {tabBadge(session) && (
              <span className={`terminal-tab-badge is-${tabBadge(session)}`}>{tabBadge(session)}</span>
            )}
            <span
              className="terminal-tab-close"
              onClick={async event => {
                event.stopPropagation()
                // The whole handler, not just the close: every await here
                // is a fetch that can be refused, and an async onClick
                // that rejects surfaces as an unhandled rejection in the
                // console and nothing whatsoever on screen. The server's
                // own words, not a paraphrase — the README promises the
                // terminal shows them verbatim.
                try {
                  await closeSession(session.id)
                  setError(null)
                  await refresh()
                } catch (e) {
                  // A locked refusal already dropped the token: the prompt is the answer.
                  if (!(gated && e instanceof LockedError)) {
                    setError(e instanceof Error ? e.message : 'could not close that session')
                  }
                }
              }}
            >×</span>
          </button>
        ))}
      </div>
        <button
          className="terminal-tab"
          disabled={creating}
          onClick={async () => {
            setCreating(true)
            try {
              const created = await openSession()
              // Cleared only on the way to a success: `error` used to be
              // set once and never cleared, so a refusal stayed on screen
              // over a panel that had since recovered.
              setError(null)
              await refresh()
              setActiveId(created.id)
            } catch (e) {
              // The 10-session cap is a 409 with a message written to be
              // read ("10 terminal sessions are already open. Close one
              // before starting another."). With no catch it reached
              // nobody: the try/finally only cleared `creating`, so the
              // + button simply did nothing.
              if (!(gated && e instanceof LockedError)) {
                setError(e instanceof Error ? e.message : 'could not open a terminal')
              }
            } finally {
              setCreating(false)
            }
          }}
        >+</button>
        {voice && !activeFinished && (
          <VoiceButton sessionId={activeId} locked={!unlocked} onLockedClip={setVoiceWaiting} />
        )}
        {!voice && voiceStatus && voiceStatus !== 'ready' && !activeFinished && (
          <VoiceOff status={voiceStatus} help={voiceHelp} reason={voiceReason} />
        )}
      </div>
      {error && <p className="terminal-error">{error}</p>}
      {!unlocked && (
        <div className="terminal-locked">
          <p>Locked{terminalLock === 'required' ? ' — type the terminal password to continue.' : ''}</p>
          {!voiceWaiting && <UnlockPrompt onUnlocked={() => {}} noPassword={terminalLock === 'no_password'} />}
        </div>
      )}
      {dropped && (
        <p className="terminal-evicted" role="status">
          Connection lost. Connecting again… The session goes on, but what you type now is not sent.
        </p>
      )}
      {evicted && (
        <p className="terminal-evicted">
          disconnected — this viewer fell behind, but the session is still running.{' '}
          <button
            className="link-button"
            onClick={() => activeId && attach(activeId).catch(() => setError('could not reattach'))}
          >
            Reattach
          </button>
        </p>
      )}
      {uncopied && (
        <p className="terminal-uncopied" role="status">
          {uncopied.failed
            ? 'This browser does not allow copying here. Select the text with Shift+drag (Option+drag on a Mac) and copy it.'
            : 'The browser held back this copy.'}{' '}
          {!uncopied.failed && <button className="link-button" onClick={() => void copyRefused()}>Copy</button>}
          <button className="link-button" onClick={() => setUncopied(null)}>Dismiss</button>
        </p>
      )}
      <div className="terminal-clip">
        <div
          className="terminal-host"
          ref={hostRef}
          onPointerDownCapture={noteInput}
          onPointerUpCapture={noteInput}
          onKeyDownCapture={noteInput}
        />
      </div>
      {phone && (
        <div className="terminal-keys">
          <button onClick={() => send('\x1b')}>esc</button>
          <button onClick={() => send('\t')}>tab</button>
          <button onClick={() => send('\x03')}>^C</button>
          <button onClick={() => send('\x1b[A')}>↑</button>
          <button onClick={() => send('\x1b[B')}>↓</button>
        </div>
      )}
    </section>
  )
}
