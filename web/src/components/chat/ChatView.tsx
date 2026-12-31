import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { DragEvent, KeyboardEvent, RefObject } from 'react'
import { flushSync } from 'react-dom'
import type { ChatAgent, ChatItem, ChatState, NoteItem } from '../../lib/chatApi'
import { settled, written } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import { NO_CARD } from '../../lib/chatQuestion'
import type { ChatViewState } from '../../lib/chatState'
import { droppedFiles, hasFiles } from '../../lib/droppedFiles'
import { openSessionWith } from '../../lib/terminal'
import { LockedError } from '../../lib/terminalLock'
import { useChat } from '../../lib/useChat'
import type { Speech } from '../../lib/useSpeech'
import { useStartChat } from '../../lib/useStartChat'
import type { ChatUploads } from '../../lib/useUploads'
import { useToTerminal, whyNotToTerminal } from '../../lib/useToTerminal'
import { visible } from '../../lib/visible'
import { ChatBar } from './ChatBar'
import { ChatComposer } from './ChatComposer'
import { ChatItems } from './ChatItems'
import { ChatQuestion } from './ChatQuestion'
import { FileNames } from './DraftFiles'
import { MoveQuestion } from './MoveQuestion'
import { StartQuestion } from './Question'

/** What a tab knows of its chat by its socket. */
export interface ChatLive {
  state: ChatState | null
  connected: boolean
  gone: boolean
  /** What a screen reader says of its open questions. */
  news: string
}

/** What is typed into a terminal to sign in. */
const SIGN_IN: Record<ChatAgent['id'], string> = { claude: 'claude', codex: 'codex login --device-auth' }

interface Props {
  agent: ChatAgent
  id: string
  /** What each chat showed last, which outlives this view. */
  views: Map<string, ChatViewState>
  draft: Draft
  onDraft: (id: string, change: (draft: Draft) => Draft) => void
  /** Another tab is shown. */
  hidden: boolean
  /** Moves when a chat was started from the dock. */
  starts?: number
  onLive: (id: string, live: ChatLive) => void
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock: 'none' | 'required' | 'no_password'
  /** Whether the server can turn speech into text. */
  voice: boolean
  speech: Speech
  uploads: ChatUploads
  /** Show the Terminal window on this tab. */
  onTerminal: (terminalId: string) => void
  /** Show this other chat. */
  onChat: (chatId: string) => void
  /** The chat has ended, and its session is in this terminal tab. */
  onMoved: (id: string, terminalId: string) => void
  /** `chat` goes on in the place of this ended one. */
  onResumed: (id: string, chat: ChatState) => void
}

/** How near the end still counts as at the end. */
const NEAR_END = 24

/** One chat: what was said, and the field to go on. */
export function ChatView({
  agent, id, views, draft, onDraft, hidden, starts = 0, onLive, terminalLock, voice, speech, uploads, onTerminal, onChat, onMoved, onResumed,
}: Props) {
  const { view, connected, gone, loadEarlier } = useChat(id, views)
  const { state } = view
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  const lastCard = useRef<HTMLElement | null>(null)
  const onceSeen = useRef<(() => void) | null>(null)

  const ended = gone || state?.status === 'ended'
  // After a restart of Eyeball no note says why it ended, nor offers to go on, or to start anew where there is no session.
  const canResume = gone && state !== null && !view.items.some(item => item.t === 'note' && item.offer === 'resume')
  const news = ended ? '' : newsOf(view.items)
  const move = useToTerminal({
    id, state, draft: written(draft), speaking: speech.busy, onTerminal, onChat, onMoved: terminalId => onMoved(id, terminalId),
  })
  const start = useStartChat({ agent, terminalLock, onTerminal, onChat: chat => onResumed(id, chat) })
  const [signingIn, setSigningIn] = useState(false)
  const [signInProblem, setSignInProblem] = useState<string | null>(null)
  const startAsk = start.ask?.kind === 'unlock' ? null : start.ask  // the window itself asks for the password
  const ask = move.ask ?? startAsk
  const busy = move.moving || start.starting || signingIn
  const problem = move.problem ?? start.problem ?? signInProblem ?? (speech.lost && `Your recording was lost: ${speech.lost}`)
  const root = useRef<HTMLDivElement>(null)
  useFocusInside(root, ask, busy)

  const begin = (what: () => void) => {
    move.setProblem(null)
    start.setProblem(null)
    setSignInProblem(null)
    what()
  }
  const stay = () => {
    move.stay()
    start.setAsk(null)
  }
  const signIn = async () => {
    setSigningIn(true)
    try {
      const { id: terminalId, typed } = await openSessionWith(SIGN_IN[agent.id])
      if (!typed) setSignInProblem(`A terminal is open, but ${agent.name} was not started in it. Type ${SIGN_IN[agent.id]} there.`)
      onTerminal(terminalId)
    } catch (e) {
      if (!(e instanceof LockedError)) setSignInProblem(e instanceof Error ? e.message : 'That did not work.')
    } finally {
      setSigningIn(false)
    }
  }

  useEffect(() => { onLive(id, { state, connected, gone, news }) }, [id, state, connected, gone, news, onLive])

  useEffect(() => {
    if (settled(draft, view) !== draft) onDraft(id, now => settled(now, view))
  }, [id, draft, view, onDraft])

  const isSeen = () => list.current !== null && list.current.clientHeight > 0
  const follow = () => {
    const el = list.current
    if (!el || !atEnd.current) return
    const card = [...el.querySelectorAll<HTMLElement>('.chat-question.is-open')].at(-1)
    const isNew = card !== undefined && card !== lastCard.current && isSeen()
    if (isNew) lastCard.current = card
    // A question that does not fit is read from its top, not from its buttons.
    el.scrollTop = isNew && card.offsetHeight > el.clientHeight ? card.offsetTop : el.scrollHeight
  }
  useLayoutEffect(follow, [view, canResume])
  // The list also gets smaller, and has no size at all in a hidden tab or a
  // docked window: what came meanwhile is followed once it has one.
  useEffect(() => {
    if (!list.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (isSeen()) onceSeen.current?.()
      follow()
    })
    observer.observe(list.current)
    return () => observer.disconnect()
  }, [])

  // Also after a fold: what grows or shrinks causes no scroll event.
  const measure = () => {
    const el = list.current
    if (el && isSeen()) atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_END
  }

  const showEarlier = async () => {
    setLoading(true)
    setError(null)
    try {
      const add = await loadEarlier()
      // In a hidden tab or a docked window there is no position to hold.
      if (!isSeen()) await new Promise<void>(resolve => { onceSeen.current = resolve })
      const el = list.current
      if (!el) return
      const fromEnd = el.scrollHeight - el.scrollTop
      flushSync(add)
      el.scrollTop = el.scrollHeight - fromEnd
    } catch (e) {
      if (!(e instanceof LockedError)) setError(e instanceof Error ? e.message : 'That did not work.')
    } finally {
      setLoading(false)
    }
  }

  const showOffer = (offer: NonNullable<NoteItem['offer']>) => {
    const button = (words: string, what: () => void, off = false) => (
      <button type="button" className="button" disabled={busy || ask !== null || off} onClick={() => begin(what)}>{words}</button>
    )
    const canMove = state !== null && !gone && whyNotToTerminal(agent, state, false) === null
    return (
      <div className="chat-answers">
        {offer === 'sign_in' && button('Sign in from a terminal', () => { void signIn() })}
        {offer === 'resume' && ended && button(state?.session_id ? 'Resume' : 'New chat', () => {
          void start.start(state?.session_id ? { session_id: state.session_id } : {})
        }, speech.busy)}
        {(offer === 'terminal' || (offer === 'resume' && ended)) && canMove && button('Open in terminal', move.begin, speech.busy)}
      </div>
    )
  }

  const [dropping, setDropping] = useState(false)
  const takesFiles = state !== null && !ended && !busy && ask === null
  // Where nothing takes them, the window itself keeps the browser from opening them.
  const onDrag = (event: DragEvent) => {
    if (!takesFiles || !hasFiles(event.dataTransfer)) return
    event.preventDefault()
    event.stopPropagation()
    event.dataTransfer.dropEffect = 'copy'
    setDropping(true)
  }
  const onDrop = (event: DragEvent) => {
    setDropping(false)
    if (!takesFiles || !hasFiles(event.dataTransfer)) return
    event.preventDefault()
    event.stopPropagation()
    const { files, note } = droppedFiles(event.dataTransfer)
    uploads.attach(files, note)
  }

  return (
    <div
      ref={root} className={`chat-view${dropping && takesFiles ? ' is-dropping' : ''}`} role="tabpanel" tabIndex={-1}
      style={{ display: hidden ? 'none' : undefined }} onDragEnter={onDrag} onDragOver={onDrag} onDrop={onDrop}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropping(false) }}
    >
      {state && !ended && (
        <ChatBar
          agent={agent} id={id} state={state} connected={connected} moving={busy || ask !== null} speaking={speech.busy}
          onToTerminal={() => begin(move.begin)}
        />
      )}
      <div className="chat-list" ref={list} onScroll={measure}>
        {view.earlier && (
          <button type="button" className="chat-earlier" disabled={loading} onClick={() => { void showEarlier() }}>
            Earlier messages
          </button>
        )}
        {error && <p className="terminal-error" role="alert">{error}</p>}
        <ChatItems
          agent={agent} items={view.items} over={ended} background={state?.background} onFold={measure} showOffer={showOffer}
          showQuestion={question => (
            <ChatQuestion
              agent={agent} modes={state?.modes ?? []} chatId={id} question={question} over={ended} onFold={measure} card={draft.cards[question.id] ?? NO_CARD}
              onCard={change => onDraft(id, now => (
                { ...now, cards: { ...now.cards, [question.id]: change(now.cards[question.id] ?? NO_CARD) } }
              ))}
            />
          )}
        />
        {canResume && (
          <div className="chat-item chat-note">
            <p>Eyeball was started anew, or the chat was closed elsewhere.</p>
            {showOffer('resume')}
          </div>
        )}
      </div>
      <p className="chat-status" role="status" aria-label="Chat">{statusText(agent, state, connected, ended)}</p>
      {ended && speech.busy && <p className="chat-about chat-hearing" role="status">Your recording is being written down.</p>}
      {problem && <p className="terminal-error" role="alert">{problem}</p>}
      {ask && (
        <div className="chat-ask" onKeyDown={event => stayOnEscape(event, stay)}>
          {move.ask && <MoveQuestion agent={agent} ask={move.ask} onYes={move.sayYes} onStay={stay} />}
          {startAsk && <StartQuestion ask={startAsk} onYes={start.sayYes} onCancel={stay} />}
        </div>
      )}
      {ended
        ? <Unsent messages={[...(state?.queue ?? []), draft]} />
        : state && (
          <ChatComposer
            agent={agent} id={id} state={state} draft={draft} onDraft={change => onDraft(id, change)} voice={voice}
            speech={speech} uploads={uploads} hidden={hidden} starts={starts} moving={move.moving || ask !== null} onToTerminal={() => begin(move.begin)}
          />
        )}
    </div>
  )
}

function stayOnEscape(event: KeyboardEvent, stay: () => void) {
  event.stopPropagation()
  if (event.key !== 'Escape') return
  event.preventDefault()
  stay()
}

/** Keeps the focus in the view when what had it goes away or is switched off: with the focus on the page, the next
 * letter typed would be one of the dashboard's shortcuts. A question gets it, and what it was asked from gets it back. */
function useFocusInside(root: RefObject<HTMLElement | null>, ask: object | null, busy: boolean) {
  const hadFocus = root.current?.contains(document.activeElement) === true
  const from = useRef<HTMLElement | null>(null)
  useLayoutEffect(() => {
    const view = root.current
    if (!view || !hadFocus) return
    if (ask || busy) {
      from.current ??= document.activeElement as HTMLElement
      const no = ask && view.querySelector<HTMLElement>('[data-cancel]')
      if (no) no.focus()
      else view.focus({ preventScroll: true })
    } else if (from.current) {
      ;(from.current.isConnected ? from.current : view).focus({ preventScroll: true })
      from.current = null
    }
    // `hadFocus` is as it was when these changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [root, ask, busy])
  useLayoutEffect(() => {
    if (hadFocus && document.activeElement === document.body) root.current?.focus({ preventScroll: true })
  })
}

function statusText({ name }: ChatAgent, state: ChatState | null, connected: boolean, ended: boolean): string {
  if (ended) return `This chat has ended.${state?.reason ? ` ${state.reason}` : ''}`
  if (!connected) return state ? 'Connection lost. Trying again…' : 'Connecting…'
  switch (state?.status) {
    case 'starting': return `${name} is starting…`
    case 'working': return `${name} is working…`
    case 'asking': return `${name} is waiting for your answer.`
    default: return ''
  }
}

function newsOf(items: ChatItem[]): string {
  const open = items.flatMap(item => (item.t === 'question' && item.question.state === 'open' ? [item.question] : []))
  if (open.length === 0) return ''
  const newest = visible(open[open.length - 1].title, true)
  return open.length === 1 ? newest : `${open.length} questions are open. The newest: ${newest}`
}

/** The owner's words that an ended chat did not take, to be copied, and the names of the files with them. */
function Unsent({ messages }: { messages: { text: string; files?: { name: string }[] }[] }) {
  const unsent = messages.filter(({ text, files }) => text.trim() || files?.length)
  if (unsent.length === 0) return null
  return (
    <div className="chat-unsent">
      <div className="chat-who">Not sent</div>
      {unsent.map(({ text, files }, i) => (
        <Fragment key={i}>
          {text.trim() && <div className="chat-text">{text}</div>}
          <FileNames files={files} />
        </Fragment>
      ))}
    </div>
  )
}
