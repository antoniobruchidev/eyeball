import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { GoneError, listChats, listChatSessions, NeedsError, openChat } from '../../lib/chatApi'
import type { ChatState, SessionRow } from '../../lib/chatApi'
import { relativeTime } from '../../lib/devices'
import { hasToken, LockedError, subscribe } from '../../lib/terminalLock'
import { useStandsStill } from '../../lib/useStandsStill'
import { UnlockPrompt } from '../UnlockPrompt'
import { Visible } from './Visible'

/** With more sessions than this, the list has a field to filter it. */
const FILTER_ABOVE = 10
const NO_SESSIONS = 'No sessions in this repo yet.'
/** How close to the edge of the browser's window the menu may come. */
const EDGE = 8

/** What `POST /api/chats` is asked: which session, and what the owner has said yes to. */
type How = NonNullable<Parameters<typeof openChat>[0]>

interface Starts {
  hooks: string[]
  servers: { name: string; command: string }[]
}

/** What the owner has to do before a choice goes on. */
type Ask =
  | { kind: 'unlock'; then: () => void }
  | { kind: 'trust'; starts: Starts; how: How }
  | { kind: 'anyway'; text: string; how: How }

/** The menu of the dock's Claude chip: a new chat, the last one, or one of the repo's sessions. It stays mounted while
 * closed, so that a start on its way still ends in a window, a question or an error. It has to be rendered beside its
 * chip. */
export function ChatMenu({ open, onOpenChange, terminalLock = 'none', onChat, onTerminal, onWindow }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock?: 'none' | 'required' | 'no_password'
  /** Show the Claude window on this chat. */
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
  const [ask, setAsk] = useState<Ask | null>(null)
  const [starting, setStarting] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  const [reads, setReads] = useState(0)  // moves to have the list read again
  const busy = useRef(false)  // as `starting`, for a second click before the next render
  const asked = useRef(ask)  // for a password that is accepted after the question has gone
  asked.current = ask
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

  const fail = (e: unknown, then: () => void) => {
    if (e instanceof LockedError) setAsk({ kind: 'unlock', then })
    else setProblem(e instanceof Error ? e.message : 'could not start Claude')
    show()
  }

  const readSessions = async () => {
    const rows = await listChatSessions()
    setSessions(rows)
    setListError(null)
    return rows
  }

  const start = async (how: How) => {
    if (busy.current) return
    busy.current = true
    setStarting(true)
    setProblem(null)
    setAsk(null)
    try {
      const chat = await openChat(how)
      done()
      onChat(chat)
    } catch (e) {
      const needs = e instanceof NeedsError ? e.needs : null
      if (e instanceof NeedsError && needs === 'terminal') {
        done()
        onTerminal(e.details.terminal_id as string)
      } else if ((needs === 'trust' || needs === 'anyway') && terminalLock !== 'none' && !hasToken()) {
        // Locked meanwhile: the password first, then the same choice, and the server asks again.
        setAsk({ kind: 'unlock', then: () => { void start(how) } })
        show()
      } else if (e instanceof NeedsError && needs === 'trust') {
        setAsk({ kind: 'trust', starts: e.details.starts as Starts, how })
        show()
      } else if (e instanceof NeedsError && needs === 'anyway') {
        setAsk({ kind: 'anyway', text: e.message, how })
        show()
      } else if (e instanceof GoneError) {
        setProblem('That session is not there any more.')
        setListShown(true)
        show()
        // After an unlock the list is read by itself: only the prompt has to go.
        await readSessions().catch(again => fail(again, () => setAsk(null)))
      } else {
        fail(e, () => { void start(how) })
      }
    } finally {
      busy.current = false
      setStarting(false)
    }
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
  }, [open])

  // On a locked device nothing that names a session stays, nor a question that was asked before.
  useLayoutEffect(() => {
    if (unlocked) return
    setSessions(null)
    setFilter('')
    setListError(null)
    setListShown(false)
    setAsk(current => (current?.kind === 'unlock' ? current : null))
  }, [unlocked])

  useEffect(() => {
    if (!open) return
    let left = false
    // Without the list of chats only "Open window" is missing.
    listChats().then(chats => { if (!left) setHasChats(chats.length > 0) }, () => {})
    return () => { left = true }
  }, [open])

  useEffect(() => {
    if (!open || !unlocked) return
    let left = false
    setListError(null)
    listChatSessions().then(
      rows => { if (!left) setSessions(rows) },
      // When locked, the entries ask for the password.
      e => { if (!left && !(e instanceof LockedError)) setListError(e instanceof Error ? e.message : 'could not list the sessions') },
    )
    return () => { left = true }
  }, [open, unlocked, reads])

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
      {starting && <p className="chat-menu-note" role="status">Starting Claude...</p>}
      {(problem ?? listError) && <p className="terminal-error" role="alert">{problem ?? listError}</p>}
      {ask?.kind === 'unlock' && (
        <div role="dialog" aria-label="Unlock to use Claude" className="chat-menu-ask">
          <p>Locked{terminalLock === 'required' ? '. Type the terminal password to continue.' : '.'}</p>
          <UnlockPrompt
            onUnlocked={() => { if (asked.current === ask) ask.then() }} noPassword={terminalLock === 'no_password'}
          />
          <button type="button" className="button" data-cancel onClick={leave}>Cancel</button>
        </div>
      )}
      {ask?.kind === 'trust' && (
        <Question
          key="trust" label="Trust this repo?" yes="Trust this repo" onCancel={leave}
          onYes={() => { void start({ ...ask.how, trust: true }) }}
        >
          <p>Claude will start in this repo and can run what the repo sets up. Trust it only if you know where it comes from.</p>
          <WhatStarts starts={ask.starts} />
        </Question>
      )}
      {ask?.kind === 'anyway' && (
        <Question
          key="anyway" label="Continue here anyway?" yes="Continue here" onCancel={leave}
          onYes={() => { void start({ ...ask.how, anyway: true }) }}
        >
          <p>{ask.text}</p>
        </Question>
      )}
      {!ask && (
        <div role="menu" aria-label="Claude" className="chat-menu-entries">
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

/** A yes or no that stands in the menu's place. The focus goes to Cancel, and the yes takes no click that was meant
 * for what stood there before. */
function Question({ label, yes, onYes, onCancel, children }: {
  label: string
  yes: string
  onYes: () => void
  onCancel: () => void
  children: ReactNode
}) {
  const buttons = useRef<HTMLDivElement>(null)
  const still = useStandsStill(buttons)
  const [tooSoon, setTooSoon] = useState(false)
  return (
    <div role="dialog" aria-label={label} className="chat-menu-ask">
      {children}
      <div ref={buttons} className="chat-menu-buttons" onPointerDown={still.press}>
        <button type="button" className="button" data-cancel onClick={onCancel}>Cancel</button>
        <button type="button" className="button" onClick={event => (still.counts(event) ? onYes() : setTooSoon(true))}>
          {yes}
        </button>
      </div>
      {tooSoon && <p className="chat-menu-note" role="status">That click came too soon. Click again.</p>}
    </div>
  )
}

/** All that the repo would run, whole. */
function WhatStarts({ starts: { hooks, servers } }: { starts: Starts }) {
  const count = hooks.length + servers.length
  if (count === 0) return <p>This repo starts nothing by itself.</p>
  return (
    <>
      <p>{count === 1 ? '1 thing would start:' : `${count} things would start:`}</p>
      {/* A stop for Tab, so that the keys can scroll it. */}
      <div role="group" aria-label="What would start" className="chat-menu-starts" tabIndex={0}>
        <ul>
          {hooks.map((hook, i) => <li key={`hook ${i}`}><Visible text={hook} /></li>)}
          {servers.map((server, i) => (
            <li key={`server ${i}`}><Visible text={`${server.name}: ${server.command}`} /></li>
          ))}
        </ul>
      </div>
    </>
  )
}
