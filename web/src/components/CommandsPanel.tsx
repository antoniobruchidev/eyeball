/** "Claude's commands": a read-only mirror of the Bash commands Claude runs
 * in the terminal tab being viewed, with their output, plus the History of
 * every stored conversation. Nothing here writes to the terminal; the only
 * things it changes are eyeball's own (mutes, Keep, the budget). */
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  applyFrame, clearHistory, conversation, earlierLabel, emptyFeed, formatSize, formatUsage,
  fullBudgetMessage, fullOutput, history, listMuted, mute, notSavedLabel, openCommandsSocket,
  setBudget, setKeep, statusLabel, ticketFor, unmute,
} from '../lib/commands'
import type { FeedState } from '../lib/commands'
import type { CommandBlock, Conversation, Usage } from '../types'

/** Within this many pixels of the bottom counts as "at the live end". */
const FOLLOW_SLACK = 30

const MiB = 1024 * 1024

// Commands are not on a tty, so colour codes are rare; when one does turn
// up it is stripped rather than shown as `^[[31m` noise. Never markup.
// eslint-disable-next-line no-control-regex
const ANSI = /\x1b\[[0-9;?]*[ -/]*[@-~]/g

const nowSeconds = () => Date.now() / 1000
const clock = (epochSeconds: number) => new Date(epochSeconds * 1000).toTimeString().slice(0, 8)

const errorText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback)

interface TickProps {
  muted: Set<string>
  onTick: (program: string, hide: boolean) => void
}

interface BlockProps extends TickProps {
  block: CommandBlock
  /** Where the block's log is stored, for "Show full output". */
  conversationId: string | null
  /** Only a running block is handed the clock (0 otherwise), so the
   * once-a-second tick re-renders running blocks alone. */
  now: number
  /** The feed is at its live end: a running block keeps its own output
   * scrolled to the newest line too. */
  follow: boolean
}

// Memoised: a long session holds many blocks, and every output frame and
// clock tick re-renders the feed.
const Block = memo(function Block({ block, conversationId, now, follow, muted, onTick }: BlockProps) {
  // The whole log, once asked for; until then the block shows the tail.
  const [full, setFull] = useState<string | null>(null)
  const [fullError, setFullError] = useState<string | null>(null)
  const output = full ?? block.output
  const text = useMemo(() => output.replace(ANSI, ''), [output])
  const outRef = useRef<HTMLPreElement | null>(null)
  const running = block.state === 'running'
  useLayoutEffect(() => {
    const el = outRef.current
    if (el && running && follow) el.scrollTop = el.scrollHeight
  }, [text, running, follow])
  const tone = block.state === 'running' ? 'run' : block.state === 'ok' ? 'ok'
    : block.state === 'failed' ? 'fail' : 'done'
  const programs = [...new Set(block.programs)]
  const truncated = full === null && block.earlierBytes > 0
  const showFull = () => {
    if (!conversationId) return
    fullOutput(conversationId, block.id)
      .then(whole => { setFullError(null); setFull(whole) })
      .catch(e => setFullError(errorText(e, 'could not load the full output')))
  }
  return (
    <div className="cmd-block">
      <div className="cmd-head">
        <span className="cmd-line">{block.command}</span>
        <span className={`cmd-status cmd-status--${tone}`}>
          {block.state === 'running' && <span className="cmd-spin" />}
          {statusLabel(block, now)}
        </span>
      </div>
      {truncated && (
        <p className="cmd-earlier">
          {earlierLabel(block.earlierBytes)}
          {/* While it runs the log is still growing; offered once it ends. */}
          {!running && conversationId && (
            <>
              {' '}
              <button className="link-button" onClick={showFull}>Show full output</button>
            </>
          )}
        </p>
      )}
      {fullError && <p className="terminal-error">{fullError}</p>}
      {text && <pre className="cmd-out" ref={outRef}>{text}</pre>}
      <div className="cmd-ticks">
        {programs.length > 0 && <span>don't show:</span>}
        {programs.map(program => (
          <label key={program}>
            <input
              type="checkbox"
              checked={muted.has(program)}
              onChange={event => onTick(program, event.target.checked)}
            />
            <code>{program}</code>
          </label>
        ))}
        {!block.saved && <span className="cmd-not-saved">{notSavedLabel(block)}</span>}
        <span className="cmd-when">{clock(block.startedAt)}</span>
      </div>
    </div>
  )
})

const clockFor = (b: CommandBlock, now: number) => (b.state === 'running' ? now : 0)

function UsageBars({ usage }: { usage: Usage | null }) {
  if (!usage) return null
  return (
    <>
      {usage.warn && <p className="cmd-warn">{formatUsage(usage)}</p>}
      {!usage.saving && <p className="cmd-warn">{fullBudgetMessage(usage)}</p>}
    </>
  )
}

function History({ now, muted, onTick }: { now: number } & TickProps) {
  const [rows, setRows] = useState<Conversation[] | null>(null)
  const [usage, setUsage] = useState<Usage | null>(null)
  const [budget, setBudgetText] = useState('')
  const [opened, setOpened] = useState<{ id: string; blocks: CommandBlock[] } | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    const body = await history()
    setRows(body.conversations)
    setUsage(body.usage)
    if (body.usage) setBudgetText(String(Math.round(body.usage.budget / MiB)))
  }, [])

  useEffect(() => {
    load().catch(e => setError(errorText(e, 'could not load the history')))
  }, [load])

  // Every action reports the server's own words and reloads, so the list,
  // the sizes and the warning bar never disagree with what is on disk.
  const run = (action: () => Promise<unknown>, fallback: string) => {
    action()
      .then(() => { setError(null); return load() })
      .catch(e => setError(errorText(e, fallback)))
  }

  if (opened) {
    return (
      <div className="cmd-history">
        <button className="link-button cmd-back" onClick={() => setOpened(null)}>← All conversations</button>
        {opened.blocks.length === 0 && <p className="window-empty">No commands stored.</p>}
        {opened.blocks.map(b => (
          <Block
            key={b.id} block={b} conversationId={opened.id} now={clockFor(b, now)} follow={false}
            muted={muted} onTick={onTick}
          />
        ))}
      </div>
    )
  }

  return (
    <div className="cmd-history">
      <UsageBars usage={usage} />
      {error && <p className="terminal-error">{error}</p>}
      {rows && rows.length === 0 && <p className="window-empty">No command history yet.</p>}
      {rows?.map(c => (
        <div key={c.id} className="cmd-conv">
          <span className="cmd-conv-meta">
            {new Date(c.startedAt * 1000).toLocaleString()} · {c.commands} command{c.commands === 1 ? '' : 's'} · {formatSize(c.bytes)}
          </span>
          <label>
            <input
              type="checkbox" checked={c.keep}
              onChange={event => run(() => setKeep(c.id, event.target.checked), 'could not change Keep')}
            />
            Keep
          </label>
          <button
            className="cmd-btn"
            onClick={() => {
              conversation(c.id)
                .then(blocks => { setError(null); setOpened({ id: c.id, blocks }) })
                .catch(e => setError(errorText(e, 'could not open that conversation')))
            }}
          >
            Open
          </button>
        </div>
      ))}
      <div className="cmd-history-foot">
        <button
          className="cmd-btn"
          onClick={() => {
            if (!window.confirm(
              'Delete every command conversation that is not kept or still running? This cannot be undone.',
            )) return
            run(clearHistory, 'could not clear the history')
          }}
        >
          Clear history
        </button>
        <form
          className="cmd-budget"
          onSubmit={event => {
            event.preventDefault()
            run(() => setBudget(Number(budget)), 'could not save the budget')
          }}
        >
          <label>
            Budget (MB)
            <input
              type="number" min={64} step={1} value={budget}
              onChange={event => setBudgetText(event.target.value)}
            />
          </label>
          <button type="submit" className="cmd-btn" aria-label="Save budget" disabled={budget.trim() === ''}>
            Save
          </button>
        </form>
      </div>
    </div>
  )
}

interface Props {
  /** The terminal tab being viewed; the window follows it. */
  sessionId: string | null
  /** Blocks shown, for the dock badge. */
  onCount: (n: number) => void
  onOpenHidden: () => void
  /** Moved by the app whenever the hidden list changes elsewhere. */
  mutedTick?: number
  /** Called after this window hides or shows a program. */
  onMutedChange?: () => void
}

export function CommandsPanel({ sessionId, onCount, onOpenHidden, mutedTick = 0, onMutedChange }: Props) {
  const [feed, setFeed] = useState<FeedState>(emptyFeed)
  const [now, setNow] = useState(nowSeconds)
  const [muted, setMuted] = useState<Set<string>>(new Set())
  const [view, setView] = useState<'live' | 'history'>('live')
  const [following, setFollowing] = useState(true)
  // 'evicted' is the server's 1013: this viewer fell behind and was
  // dropped; the commands are still being watched. Anything else is a
  // plain disconnect. Both offer Reattach, which bumps `attempt`.
  const [lost, setLost] = useState<'evicted' | 'closed' | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const feedRef = useRef<HTMLDivElement | null>(null)

  // The attach-sequence guard from TerminalPanel: bumped at the start of
  // every attach and by the cleanup, and checked after the ticket's await
  // and at the top of every socket handler, so a superseded attach can
  // neither open a socket nor write a stale tab's frames into this one.
  const attachSeq = useRef(0)
  const socketRef = useRef<WebSocket | null>(null)

  useEffect(() => {
    attachSeq.current += 1
    const seq = attachSeq.current
    socketRef.current?.close()
    socketRef.current = null
    setFeed(emptyFeed)
    setLost(null)
    setError(null)
    setFollowing(true)
    if (!sessionId) return
    // Fetched immediately before opening: a ticket is single use and
    // expires in seconds.
    ticketFor(sessionId)
      .then(ticket => {
        if (seq !== attachSeq.current) return
        const socket = openCommandsSocket(ticket)
        socketRef.current = socket
        socket.onmessage = event => {
          if (seq !== attachSeq.current) { socket.close(); return }
          let frame: unknown
          try { frame = JSON.parse(String(event.data)) } catch { return }
          setFeed(f => applyFrame(f, frame))
        }
        socket.onerror = () => {
          if (seq !== attachSeq.current) socket.close()
        }
        socket.onclose = event => {
          if (seq !== attachSeq.current) return
          setLost(event.code === 1013 ? 'evicted' : 'closed')
        }
      })
      .catch(e => {
        if (seq !== attachSeq.current) return
        setError(errorText(e, 'could not open the commands feed'))
        // No socket was opened, so nothing will report a close: offer the
        // same Reattach a dropped socket does.
        setLost('closed')
      })
    return () => {
      attachSeq.current += 1
      socketRef.current?.close()
      socketRef.current = null
    }
  }, [sessionId, attempt])

  const count = feed.blocks.length
  useEffect(() => { onCount(count) }, [count, onCount])

  useEffect(() => {
    let cancelled = false
    listMuted()
      .then(list => { if (!cancelled) setMuted(new Set(list.map(m => m.program))) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [mutedTick])

  // A running block's "running 4s" moves once a second; nothing else does.
  const running = feed.blocks.some(b => b.state === 'running')
  useEffect(() => {
    if (!running) return
    setNow(nowSeconds())
    const timer = setInterval(() => setNow(nowSeconds()), 1000)
    return () => clearInterval(timer)
  }, [running])

  // Every checkbox for a program reads the one set, so ticking any of them
  // updates them all. Blocks already on screen stay: muting never reaches
  // back.
  const onTick = useCallback((program: string, hide: boolean) => {
    (hide ? mute(program) : unmute(program))
      .then(() => {
        setError(null)
        setMuted(current => {
          const next = new Set(current)
          if (hide) next.add(program)
          else next.delete(program)
          return next
        })
        onMutedChange?.()
      })
      .catch(e => setError(errorText(e, hide ? 'could not hide that program' : 'could not show that program')))
  }, [onMutedChange])

  // Stick to the live end while the human is there; scrolling up stops it.
  useLayoutEffect(() => {
    const el = feedRef.current
    if (el && following && view === 'live') el.scrollTop = el.scrollHeight
  }, [feed.blocks, following, view])

  const onScroll = () => {
    const el = feedRef.current
    if (!el) return
    setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_SLACK)
  }

  const backToLive = () => {
    const el = feedRef.current
    if (el) el.scrollTop = el.scrollHeight
    setFollowing(true)
  }

  return (
    <section className="commands">
      <div className="commands-bar">
        <span className="commands-ro">read-only</span>
        <button
          className="link-button" aria-pressed={view === 'history'}
          onClick={() => setView(v => (v === 'history' ? 'live' : 'history'))}
        >
          History
        </button>
        <button className="link-button" onClick={onOpenHidden}>Hidden programs…</button>
      </div>
      {error && <p className="terminal-error">{error}</p>}
      {view === 'history' ? (
        <div className="commands-scroll">
          <History now={now} muted={muted} onTick={onTick} />
        </div>
      ) : (
        <div className="commands-scroll" ref={feedRef} onScroll={onScroll} aria-label="Command feed">
          {!sessionId && (
            <p className="window-empty">Open a terminal and run Claude in it to see its commands here.</p>
          )}
          {!feed.linux && <p className="cmd-note">Mirroring Claude's commands needs Linux.</p>}
          {feed.unsupported && <p className="cmd-note">Can't mirror commands from this Claude Code version.</p>}
          {lost && (
            <p className="terminal-evicted">
              {lost === 'evicted'
                ? 'disconnected — this viewer fell behind, but the commands are still being watched.'
                : 'disconnected from the commands feed.'}{' '}
              <button className="link-button" onClick={() => setAttempt(a => a + 1)}>Reattach</button>
            </p>
          )}
          <UsageBars usage={feed.usage} />
          <div className="cmd-feed">
            {feed.blocks.map(b => (
              <Block
                key={b.id} block={b} conversationId={feed.conversationId} now={clockFor(b, now)}
                follow={following} muted={muted} onTick={onTick}
              />
            ))}
          </div>
          {!following && <button className="cmd-jump" onClick={backToLive}>↓ Back to live</button>}
        </div>
      )}
    </section>
  )
}
