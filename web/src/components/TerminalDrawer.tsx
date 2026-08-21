import { useCallback, useEffect, useRef, useState } from 'react'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import {
  closeSession, debounce, decodeDown, encodeResize, listSessions,
  openSession, openSocket, peekOffset, sendIfOpen, ticketFor,
} from '../lib/terminal'
import type { TerminalSession } from '../types'

const HEIGHT_KEY = 'eyeball.terminal.height'
const DEFAULT_HEIGHT = 320
const MIN_HEIGHT = 120
// Same fraction startDrag clamps live dragging to — a persisted value from
// a bigger monitor, or hand-edited garbage, must not render an oversized
// drawer on load just because it happens to clear MIN_HEIGHT.
const MAX_HEIGHT_RATIO = 0.8
const PHONE_WIDTH = 700

// Same reasoning as ServicesStrip's readCollapsed: localStorage throws
// rather than returning null in some privacy modes, and this runs during
// render with no error boundary above it.
function readHeight(): number {
  try {
    const stored = Number(window.localStorage.getItem(HEIGHT_KEY))
    const ceiling = window.innerHeight * MAX_HEIGHT_RATIO
    return Number.isFinite(stored) && stored >= MIN_HEIGHT && stored <= ceiling
      ? stored
      : DEFAULT_HEIGHT
  } catch {
    return DEFAULT_HEIGHT
  }
}

function writeHeight(height: number) {
  try {
    window.localStorage.setItem(HEIGHT_KEY, String(height))
  } catch {
    // Nothing to do — the drawer just forgets its size this session.
  }
}

export function TerminalDrawer({ enabled }: { enabled: boolean }) {
  const [open, setOpen] = useState(false)
  const [peek, setPeek] = useState(false)
  const [height, setHeight] = useState(readHeight)
  const [sessions, setSessions] = useState<TerminalSession[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [offset, setOffset] = useState(0)
  // A phone feature: rotating the device across the width threshold must
  // reflow the key bar and body height without waiting for some unrelated
  // re-render to happen to notice — read live via a resize listener below,
  // not once at render.
  const [phone, setPhone] = useState(() => window.innerWidth < PHONE_WIDTH)
  // Set only on a 1013 close — the server evicting THIS viewer for falling
  // behind. The session itself is still running; this is not "the shell
  // exited" and must not be worded like it. Cleared as soon as a fresh
  // attach starts, whether from the Reattach button or a tab switch.
  const [evicted, setEvicted] = useState(false)
  // Guards the + button against a double tap opening two real shells
  // before the first openSession() round-trip returns — there is a hard
  // cap of 4 sessions per repo, so two accidental creates burns half of
  // it. Cleared in a finally so a failed create does not leave it stuck.
  const [creating, setCreating] = useState(false)

  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  // Bumped and captured at the synchronous start of every attach() call.
  // termRef.current !== term (compared against the Terminal instance) only
  // catches unmount/replacement — while the drawer stays open every
  // attach() closes over the SAME Terminal, so it can never tell two
  // overlapping attach() calls apart (tab A clicked, then tab B before A's
  // ticketFor round-trip resolves — routine on the mobile/tunnel path this
  // feature exists for). The sequence number is what actually identifies
  // "am I still the current attach", checked after every await and at the
  // top of every socket handler; the termRef check stays alongside it for
  // the case the counter does not cover.
  const attachSeq = useRef(0)
  // Read inside socket handlers registered by whichever attach() is
  // current, so a tab switch while the drawer is peeked is seen even
  // though the handler closure was created before the switch.
  const peekRef = useRef(false)

  const attach = useCallback(async (id: string) => {
    attachSeq.current += 1
    const seq = attachSeq.current
    // Closed synchronously, before any await: a superseded attach must
    // never be the one left holding a socket that no cleanup will reach.
    socketRef.current?.close()
    const term = termRef.current
    if (!term) return
    term.reset()
    setEvicted(false)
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
    if (seq !== attachSeq.current) return
    // openSocket, never `new WebSocket(wsUrl(...))` — it is the one place
    // that sets binaryType to 'arraybuffer'. A raw socket defaults to
    // 'blob' and decodeDown silently returns `{kind:'ignored'}` for every
    // frame: a terminal that renders nothing, with no error anywhere.
    const socket = openSocket(ticket)
    socketRef.current = socket
    socket.onopen = () => {
      // Superseded between opening and this event firing — close rather
      // than merely return, since nothing else will close this socket now
      // that socketRef.current has already moved on to a newer one.
      if (seq !== attachSeq.current) { socket.close(); return }
      if (termRef.current !== term) return // the drawer unmounted underneath this
      // Collapsing to the peek row must never resize the pty — a tab
      // switch that lands here while peeked would otherwise send a real
      // resize to a session the human cannot even see the height of.
      if (peekRef.current) return
      fitRef.current?.fit()
      sendIfOpen(socket, encodeResize(term.cols, term.rows))
    }
    socket.onmessage = event => {
      if (seq !== attachSeq.current) { socket.close(); return }
      if (termRef.current !== term) return
      const frame = decodeDown(event)
      if (frame.kind === 'bytes') term.write(new Uint8Array(frame.data))
      else if (frame.kind === 'exit') {
        exited = true
        term.write(`\r\n[session exited with status ${frame.status ?? '?'}]\r\n`)
        // Guarded like every other async continuation here: this can
        // resolve after unmount or after a newer attach() has superseded
        // it, and a stale session list must not overwrite a fresher one.
        listSessions()
          .then(list => { if (seq === attachSeq.current) setSessions(list) })
          .catch(() => {})
      }
    }
    socket.onerror = () => {
      if (seq !== attachSeq.current) { socket.close(); return }
      setError('terminal connection failed')
    }
    socket.onclose = event => {
      // A stale handler from an attach this component has already moved
      // on from — either a newer attach() (the sequence number) or the
      // drawer unmounting (termRef, which the counter does not cover). The
      // socket is already closing/closed by the time onclose fires either
      // way, so there is nothing left to close here.
      if (seq !== attachSeq.current) return
      if (termRef.current !== term) return
      if (exited) return // already reported via the exit frame
      if (event.code === 1013) {
        // This viewer fell behind the session's output and the server
        // evicted it to protect the pty from an unbounded backlog. The
        // session is still alive and reattachable — say so, and offer the
        // reattach rather than presenting this as the shell exiting.
        setEvicted(true)
      } else {
        term.write('\r\n[disconnected]\r\n')
      }
    }
  }, [])

  // One terminal instance for the drawer, reused across sessions: xterm
  // owns a canvas and a hidden textarea, and rebuilding it per tab would
  // steal focus and drop keystrokes mid-command.
  useEffect(() => {
    if (!open || !hostRef.current || termRef.current) return
    const term = new Terminal({
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize: 13,
      theme: { background: '#12141a' },
      scrollback: 5000,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(hostRef.current)
    fit.fit()
    term.onData(data => sendIfOpen(socketRef.current, new TextEncoder().encode(data)))
    term.onCursorMove(() => {
      // Only while peeking: `offset` is read by nothing else, and setting
      // it on every cursor move re-rendered the whole drawer once per row
      // of output — a `yes` in the terminal became a React render loop.
      if (!peekRef.current) return
      const rowHeight = hostRef.current
        ? hostRef.current.clientHeight / Math.max(term.rows, 1)
        : 0
      setOffset(peekOffset(term.buffer.active.cursorY, rowHeight))
    })
    termRef.current = term
    fitRef.current = fit
    return () => {
      socketRef.current?.close()
      term.dispose()
      termRef.current = null
      fitRef.current = null
    }
  }, [open])

  useEffect(() => {
    const onResize = () => setPhone(window.innerWidth < PHONE_WIDTH)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // Keeps attach()'s onopen closure able to read the CURRENT peek state:
  // the closure is created once per attach() call, but peek can flip while
  // that closure is still waiting on a socket to open.
  useEffect(() => {
    peekRef.current = peek
  }, [peek])

  useEffect(() => {
    if (!open) return
    // Same idiom as ServicesStrip's log-refresh effect: a slow first run
    // that resolves after the drawer was closed and reopened (or after a
    // second run already started) would otherwise stomp fresher
    // sessions/activeId state with what it fetched a beat too late.
    let cancelled = false
    listSessions()
      .then(async existing => {
        if (cancelled) return
        setSessions(existing)
        const live = existing.filter(s => !s.exited)
        const target = live.length > 0 ? live[live.length - 1] : await openSession()
        if (cancelled) return
        if (live.length === 0) setSessions(current => [...current, target])
        setActiveId(target.id)
      })
      .catch(e => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'could not open a terminal')
      })
    return () => { cancelled = true }
  }, [open])

  useEffect(() => {
    if (open && activeId) attach(activeId).catch(() => setError('could not attach'))
  }, [open, activeId, attach])

  // Resizing the drawer resizes the pty — but collapsing to the peek row
  // must not, so the fit is skipped while peeking.
  useEffect(() => {
    if (!open || peek) return
    const send = debounce((cols: number, rows: number) => {
      sendIfOpen(socketRef.current, encodeResize(cols, rows))
    }, 100)
    const onResize = () => {
      fitRef.current?.fit()
      const term = termRef.current
      if (term) send(term.cols, term.rows)
    }
    onResize()
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('resize', onResize)
      // Without this, an unmount (or a switch into peek) inside the
      // debounce window still fires later, against a socket that may
      // already be closed by the time the timer runs.
      send.cancel()
    }
  }, [open, peek, height])

  const startDrag = (event: React.PointerEvent) => {
    const startY = event.clientY
    const startHeight = height
    const move = (moved: PointerEvent) => {
      const next = Math.min(
        Math.max(startHeight + (startY - moved.clientY), MIN_HEIGHT),
        window.innerHeight * MAX_HEIGHT_RATIO,
      )
      setHeight(next)
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      setHeight(current => { writeHeight(current); return current })
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  const send = (data: string) => sendIfOpen(socketRef.current, new TextEncoder().encode(data))

  if (!enabled) return null
  if (!open) {
    return (
      <button className="terminal-open" onClick={() => setOpen(true)}>
        ⌨ terminal
      </button>
    )
  }

  const bodyHeight = peek ? 'var(--terminal-row)' : phone ? '70vh' : `${height}px`

  return (
    <section className="terminal-drawer" style={{ height: bodyHeight }}>
      <div className="terminal-grip" onPointerDown={startDrag} />
      <div className="terminal-bar">
        {sessions.filter(s => !s.exited).map(session => (
          <button
            key={session.id}
            className={session.id === activeId ? 'terminal-tab is-active' : 'terminal-tab'}
            onClick={() => setActiveId(session.id)}
          >
            {session.id.slice(0, 6)}
            <span
              className="terminal-tab-close"
              onClick={async event => {
                event.stopPropagation()
                // The whole handler, not just the close: every await here
                // is a fetch that can be refused, and an async onClick
                // that rejects surfaces as an unhandled rejection in the
                // console and nothing whatsoever on screen. The server's
                // own words, not a paraphrase — the README promises the
                // drawer shows them verbatim.
                try {
                  await closeSession(session.id)
                  setError(null)
                  const fresh = await listSessions()
                  setSessions(fresh)
                  // The functional form, not a check against the
                  // `activeId` this handler closed over: that value is
                  // from click time, and closeSession/listSessions is a
                  // round trip long enough for the human to have already
                  // switched to a different tab. Deciding against activeId
                  // as it is NOW — at resume time — is what stops this
                  // from overwriting a tab they deliberately picked in
                  // between.
                  setActiveId(current => {
                    if (current !== session.id) return current
                    const live = fresh.filter(s => !s.exited)
                    return live.length > 0 ? live[live.length - 1].id : null
                  })
                } catch (e) {
                  setError(e instanceof Error ? e.message : 'could not close that session')
                }
              }}
            >×</span>
          </button>
        ))}
        <button
          className="terminal-tab"
          disabled={creating}
          onClick={async () => {
            setCreating(true)
            try {
              const created = await openSession()
              // Cleared only on the way to a success: `error` used to be
              // set once and never cleared, so a refusal stayed on screen
              // over a drawer that had since recovered.
              setError(null)
              setSessions(await listSessions())
              setActiveId(created.id)
            } catch (e) {
              // The 4-session cap is a 409 with a message written to be
              // read ("4 terminal sessions are already open. Close one
              // before starting another."). With no catch it reached
              // nobody: the try/finally only cleared `creating`, so the
              // + button simply did nothing.
              setError(e instanceof Error ? e.message : 'could not open a terminal')
            } finally {
              setCreating(false)
            }
          }}
        >+</button>
        <span className="terminal-spacer" />
        <button className="terminal-icon" onClick={() => setPeek(!peek)}>
          {peek ? '▴' : '▾'}
        </button>
        <button className="terminal-icon" onClick={() => setOpen(false)}>×</button>
      </div>
      {error && <p className="terminal-error">{error}</p>}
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
      <div className="terminal-clip" data-peek={peek ? 'yes' : 'no'}>
        <div
          className="terminal-host"
          ref={hostRef}
          style={{ transform: peek ? `translateY(${offset}px)` : undefined }}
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
