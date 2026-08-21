import { useCallback, useEffect, useRef, useState } from 'react'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import {
  closeSession, debounce, decodeDown, encodeResize, listSessions,
  openSession, openSocket, peekOffset, ticketFor,
} from '../lib/terminal'
import type { TerminalSession } from '../types'

const HEIGHT_KEY = 'eyeball.terminal.height'
const DEFAULT_HEIGHT = 320
const MIN_HEIGHT = 120
const PHONE_WIDTH = 700

// Same reasoning as ServicesStrip's readCollapsed: localStorage throws
// rather than returning null in some privacy modes, and this runs during
// render with no error boundary above it.
function readHeight(): number {
  try {
    const stored = Number(window.localStorage.getItem(HEIGHT_KEY))
    return Number.isFinite(stored) && stored >= MIN_HEIGHT ? stored : DEFAULT_HEIGHT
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
  // Set only on a 1013 close — the server evicting THIS viewer for falling
  // behind. The session itself is still running; this is not "the shell
  // exited" and must not be worded like it. Cleared as soon as a fresh
  // attach starts, whether from the Reattach button or a tab switch.
  const [evicted, setEvicted] = useState(false)

  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const socketRef = useRef<WebSocket | null>(null)

  const attach = useCallback(async (id: string) => {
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
    // openSocket, never `new WebSocket(wsUrl(...))` — it is the one place
    // that sets binaryType to 'arraybuffer'. A raw socket defaults to
    // 'blob' and decodeDown silently returns `{kind:'ignored'}` for every
    // frame: a terminal that renders nothing, with no error anywhere.
    const socket = openSocket(ticket)
    socketRef.current = socket
    socket.onopen = () => {
      if (termRef.current !== term) return
      fitRef.current?.fit()
      socket.send(encodeResize(term.cols, term.rows))
    }
    socket.onmessage = event => {
      if (termRef.current !== term) return
      const frame = decodeDown(event)
      if (frame.kind === 'bytes') term.write(new Uint8Array(frame.data))
      else if (frame.kind === 'exit') {
        exited = true
        term.write(`\r\n[session exited with status ${frame.status ?? '?'}]\r\n`)
        listSessions().then(setSessions).catch(() => {})
      }
    }
    socket.onerror = () => setError('terminal connection failed')
    socket.onclose = event => {
      // A stale handler from an attach this component has already moved
      // on from (a tab switch, or the drawer unmounting) — the terminal it
      // was writing to may already be reset or disposed.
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
    term.onData(data => socketRef.current?.send(new TextEncoder().encode(data)))
    term.onCursorMove(() => {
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
    if (!open) return
    listSessions()
      .then(async existing => {
        setSessions(existing)
        const live = existing.filter(s => !s.exited)
        const target = live.length > 0 ? live[live.length - 1] : await openSession()
        if (live.length === 0) setSessions(current => [...current, target])
        setActiveId(target.id)
      })
      .catch(e => setError(e instanceof Error ? e.message : 'could not open a terminal'))
  }, [open])

  useEffect(() => {
    if (open && activeId) attach(activeId).catch(() => setError('could not attach'))
  }, [open, activeId, attach])

  // Resizing the drawer resizes the pty — but collapsing to the peek row
  // must not, so the fit is skipped while peeking.
  useEffect(() => {
    if (!open || peek) return
    const send = debounce((cols: number, rows: number) => {
      socketRef.current?.send(encodeResize(cols, rows))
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
        window.innerHeight * 0.8,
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

  const send = (data: string) => socketRef.current?.send(new TextEncoder().encode(data))

  if (!enabled) return null
  if (!open) {
    return (
      <button className="terminal-open" onClick={() => setOpen(true)}>
        ⌨ terminal
      </button>
    )
  }

  const phone = window.innerWidth < PHONE_WIDTH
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
                await closeSession(session.id)
                setSessions(await listSessions())
              }}
            >×</span>
          </button>
        ))}
        <button
          className="terminal-tab"
          onClick={async () => {
            const created = await openSession()
            setSessions(await listSessions())
            setActiveId(created.id)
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
