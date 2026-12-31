import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { listChats, listChatSessions } from '../../lib/chatApi'
import type { ChatAgent, ChatState, SessionRow } from '../../lib/chatApi'
import { relativeTime } from '../../lib/devices'
import { hasToken, LockedError, subscribe } from '../../lib/terminalLock'
import { useStartChat } from '../../lib/useStartChat'
import { UnlockPrompt } from '../UnlockPrompt'
import { StartQuestion } from './Question'
import { Visible } from './Visible'

/** With more sessions than this, the list has a field to filter it. */
const FILTER_ABOVE = 10
const NO_SESSIONS = 'No sessions in this repo yet.'
/** How close to the edge of the browser's window the menu may come. */
const EDGE = 8

/** The menu of an agent's chip in the dock: a new chat, the last one, or one of the repo's sessions. It stays mounted while
 * closed, so that a start on its way still ends in a window, a question or an error. It has to be rendered beside its
 * chip. */
export function ChatMenu({ agent, open, onOpenChange, terminalLock = 'none', onChat, onTerminal, onWindow }: {
  agent: ChatAgent
  open: boolean
  onOpenChange: (open: boolean) => void
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock?: 'none' | 'required' | 'no_password'
  /** Show the agent's window on this chat. */
  onChat: (chat: ChatState) => void
  /** Show the Terminal window on this tab. */
  onTerminal: (terminalId: string) => void
  onWindow: () => void
}) {
  const holdsToken = useSyncExternalStore(subscribe, hasToken)
  const unlocked = terminalLock === 'none' || holdsToken
  const [sessions, setSessions] = useState<SessionRow[] | null>(null)
  const [hasChats, setHasChats] = useState(false)
  const [listShown, setListShown] = useState(false)
  const [filter, setFilter] = useState('')
  const [listError, setListError] = useState<string | null>(null)
  const [reads, setReads] = useState(0)  // moves to have the list read again
  const root = useRef<HTMLDivElement>(null)

  const chip = () => root.current?.parentElement?.querySelector<HTMLElement>('[aria-haspopup]')
  const close = useCallback(() => onOpenChange(false), [onOpenChange])
  const leave = () => {
    close()
    chip()?.focus()
  }
  /** After a choice is through: the focus goes back to the chip, unless the owner has taken it elsewhere. */
  const done = () => {
    if (root.current?.contains(document.activeElement)) leave()
    else close()
  }
  /** For what the owner has to see, also when the menu was closed meanwhile. */
  const show = () => onOpenChange(true)

  const { ask, setAsk, starting, setStarting, busy, problem, setProblem, fail, start, sayYes } = useStartChat({
    agent, terminalLock,
    onChat: chat => { done(); onChat(chat) },
    onTerminal: id => { done(); onTerminal(id) },
    onStopped: show,
    onGone: async () => {
      setListShown(true)
      // After an unlock the list is read by itself: only the prompt has to go.
      await readSessions().catch(again => fail(again, () => setAsk(null)))
    },
  })
  const asked = useRef(ask)  // for a password that is accepted after the question has gone
  asked.current = ask

  const readSessions = async () => {
    const rows = await listChatSessions(agent.id)
    setSessions(rows)
    setListError(null)
    return rows
  }

  /** The newest session, as the menu names it; after an unlock the list is read first. */
  const continueLast = async (known: SessionRow[] | null) => {
    setAsk(null)
    let rows = known
    if (!rows) {
      busy.current = true
      setStarting(true)
      try {
        rows = await readSessions()
      } catch (e) {
        fail(e, () => { void continueLast(null) })
        return
      } finally {
        busy.current = false
        setStarting(false)
      }
    }
    if (rows.length > 0) {
      await start({ session_id: rows[0].session_id })
    } else {
      setProblem(NO_SESSIONS)
      show()
    }
  }

  /** A choice from the menu, after the unlock where one is needed. */
  const choose = (then: () => void) => {
    if (busy.current) return
    setProblem(null)
    if (unlocked) then()
    else setAsk({ kind: 'unlock', then })
  }

  const toggleList = () => {
    if (listShown) {
      setListShown(false)
      return
    }
    choose(() => {
      setAsk(null)
      setListShown(true)
      if (listError) setReads(n => n + 1)
    })
  }

  // Each opening starts afresh: nothing said yes to is kept.
  useEffect(() => {
    if (open) return
    setSessions(null)
    setHasChats(false)
    setListShown(false)
    setFilter('')
    setAsk(null)
    setProblem(null)
    setListError(null)
  }, [open, setAsk, setProblem])

  // On a locked device nothing that names a session stays, nor a question that was asked before.
  useLayoutEffect(() => {
    if (unlocked) return
    setSessions(null)
    setFilter('')
    setListError(null)
    setListShown(false)
    setAsk(current => (current?.kind === 'unlock' ? current : null))
  }, [unlocked, setAsk])

  useEffect(() => {
    if (!open) return
    let left = false
    // Without the list of chats only "Open window" is missing.
    listChats(agent.id).then(chats => { if (!left) setHasChats(chats.length > 0) }, () => {})
    return () => { left = true }
  }, [open, agent.id])

  useEffect(() => {
    if (!open || !unlocked) return
    let left = false
    setListError(null)
    listChatSessions(agent.id).then(
      rows => { if (!left) setSessions(rows) },
      // When locked, the entries ask for the password.
      e => { if (!left && !(e instanceof LockedError)) setListError(e instanceof Error ? e.message : 'could not list the sessions') },
    )
    return () => { left = true }
  }, [open, unlocked, reads, agent.id])

  // Into the menu, or into what it asks; but not away from somewhere else the owner has gone meanwhile.
  useLayoutEffect(() => {
    const focused = document.activeElement
    if (!open || (focused !== document.body && !root.current?.parentElement?.contains(focused))) return
    const first = ask?.kind === 'unlock' ? 'input, [data-cancel]' : ask ? '[data-cancel]' : '[role="menuitem"]'
    root.current?.querySelector<HTMLElement>(first)?.focus()
  }, [open, ask])

  // A list read again may take the focused row with it.
  useLayoutEffect(() => {
    if (open && document.activeElement === document.body) root.current?.focus()
  }, [open, sessions])

  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const menu = root.current
      const at = chip()?.getBoundingClientRect()
      if (!menu || !at) return
      menu.style.left = `${Math.max(EDGE, Math.min(at.left, window.innerWidth - menu.offsetWidth - EDGE))}px`
      menu.style.bottom = `${window.innerHeight - at.top + 6}px`
      menu.style.maxHeight = `${Math.max(0, at.top - 6 - EDGE)}px`
    }
    place()
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [open])

  // Keys that come from outside the menu, as when the focus was lost. None may reach the dashboard's shortcuts, which
  // listen on the window; those from inside end at `onKeyDown`.
  useEffect(() => {
    if (!open) return
    const heard = (event: globalThis.KeyboardEvent) => {
      event.stopPropagation()
      if (event.key !== 'Escape') return
      event.preventDefault()
      const at = event.target as Node
      close()
      if (at === document.body || root.current?.parentElement?.contains(at)) chip()?.focus()
    }
    document.addEventListener('keydown', heard)
    return () => document.removeEventListener('keydown', heard)
  }, [open, close])

  useEffect(() => {
    if (!open) return
    const outside = (event: Event) => {
      if (!root.current?.parentElement?.contains(event.target as Node)) close()
    }
    // A click into the preview's page tells this one nothing but that it lost the focus.
    const blurred = () => { if (document.activeElement instanceof HTMLIFrameElement) close() }
    document.addEventListener('pointerdown', outside, true)
    window.addEventListener('blur', blurred)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      window.removeEventListener('blur', blurred)
    }
  }, [open, close])

  const onKeyDown = (event: KeyboardEvent) => {
    event.stopPropagation()  // the dashboard's shortcuts, as `p` for pass, are not meant here
    if (event.key === 'Escape') {
      event.preventDefault()
      leave()
      return
    }
    if (ask) return
    if (event.key === 'Tab') {  // on from the chip
      leave()
      return
    }
    const stops = [...root.current!.querySelectorAll<HTMLElement>('[role="menuitem"], input')]
    const at = stops.indexOf(document.activeElement as HTMLElement)
    const inField = event.target instanceof HTMLInputElement
    let next: number
    if (event.key === 'ArrowDown') next = (at + 1) % stops.length
    else if (event.key === 'ArrowUp') next = (at <= 0 ? stops.length : at) - 1
    else if (event.key === 'Home' && !inField) next = 0
    else if (event.key === 'End' && !inField) next = stops.length - 1
    else return
    event.preventDefault()
    stops[next].focus()
  }

  const listed = unlocked ? sessions : null  // also a list that arrives after the lock shows nothing
  const newest = listed?.[0]
  // On a locked device there is no list to wait for: the password comes first.
  const noLast = unlocked && !newest
  const wanted = filter.trim().toLowerCase()
  const matching = listed?.filter(row => `${row.title}\n${row.branch ?? ''}`.toLowerCase().includes(wanted)) ?? []

  const entry = (label: ReactNode, onPick: () => void, more: { off?: boolean; expanded?: boolean } = {}) => (
    <button
      type="button" role="menuitem" tabIndex={-1} className="chat-menu-item"
      aria-disabled={starting || more.off || undefined} aria-expanded={more.expanded}
      onClick={() => { if (!starting && !more.off) onPick() }}
    >
      {label}
    </button>
  )

  if (!open) return null
  return (
    <div ref={root} className="chat-menu" tabIndex={-1} onKeyDown={onKeyDown}>
      {starting && <p className="chat-menu-note" role="status">Starting {agent.name}...</p>}
      {(problem ?? listError) && <p className="terminal-error" role="alert">{problem ?? listError}</p>}
      {ask?.kind === 'unlock' && (
        <div role="dialog" aria-label={`Unlock to use ${agent.name}`} className="chat-menu-ask">
          <p>Locked{terminalLock === 'required' ? '. Type the terminal password to continue.' : '.'}</p>
          <UnlockPrompt
            onUnlocked={() => { if (asked.current === ask) ask.then() }} noPassword={terminalLock === 'no_password'}
          />
          <button type="button" className="button" data-cancel onClick={leave}>Cancel</button>
        </div>
      )}
      {ask && ask.kind !== 'unlock' && <StartQuestion ask={ask} onYes={sayYes} onCancel={leave} />}
      {!ask && (
        <div role="menu" aria-label={agent.name} className="chat-menu-entries">
          {entry('New chat', () => choose(() => { void start({}) }))}
          {entry(
            <>
              Continue last
              {newest && <span className="chat-menu-about"><Visible text={newest.title} oneLine /></span>}
              {!newest && listError && <span className="chat-menu-about">{listError}</span>}
            </>,
            () => choose(() => { void continueLast(sessions) }),
            { off: noLast },
          )}
          {entry('Resume session', toggleList, { expanded: listShown })}
          {listShown && listed && listed.length > FILTER_ABOVE && (
            <input
              className="chat-menu-filter" aria-label="Filter sessions" placeholder="Filter"
              value={filter} onChange={event => setFilter(event.target.value)}
            />
          )}
          {listShown && (
            <div role="group" aria-label="Sessions" className="chat-menu-sessions">
              {listed === null && !listError && <p className="chat-menu-note">Loading...</p>}
              {listed?.length === 0 && <p className="chat-menu-note">{NO_SESSIONS}</p>}
              {listed !== null && listed.length > 0 && matching.length === 0 && (
                <p className="chat-menu-note">No session matches.</p>
              )}
              {matching.map(row => (
                <SessionEntry
                  key={row.session_id} row={row} entry={entry}
                  onPick={() => choose(() => { void start({ session_id: row.session_id }) })}
                />
              ))}
            </div>
          )}
          {hasChats && entry('Open window', () => { done(); onWindow() })}
        </div>
      )}
    </div>
  )
}

function SessionEntry({ row, entry, onPick }: {
  row: SessionRow
  entry: (label: ReactNode, onPick: () => void) => ReactNode
  onPick: () => void
}) {
  const when = relativeTime(new Date(row.changed * 1000).toISOString())
  return entry(
    <>
      <span className="chat-menu-title"><Visible text={row.title} oneLine /></span>
      <span className="chat-menu-about">
        {row.branch && <><Visible text={row.branch} oneLine />{' · '}</>}{when}
      </span>
      {row.open && <span className="chat-menu-mark">{markOf(row.open)}</span>}
    </>,
    onPick,
  )
}

function markOf({ where }: NonNullable<SessionRow['open']>): string {
  if (where === 'terminal') return 'open in a terminal'
  return where === 'chat' ? 'open here' : 'may be open elsewhere'
}
