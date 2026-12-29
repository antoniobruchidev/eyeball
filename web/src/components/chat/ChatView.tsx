import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { ChatItem, ChatState } from '../../lib/chatApi'
import { settled } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import { NO_CARD } from '../../lib/chatQuestion'
import { LockedError } from '../../lib/terminalLock'
import { useChat } from '../../lib/useChat'
import { visible } from '../../lib/visible'
import { ChatComposer } from './ChatComposer'
import { ChatItems } from './ChatItems'
import { ChatQuestion } from './ChatQuestion'

/** What a tab knows of its chat by its socket. */
export interface ChatLive { state: ChatState | null; connected: boolean; gone: boolean }

interface Props {
  id: string
  draft: Draft
  onDraft: (id: string, change: (draft: Draft) => Draft) => void
  /** Another tab is shown. */
  hidden: boolean
  onLive: (id: string, live: ChatLive) => void
}

/** How near the end still counts as at the end. */
const NEAR_END = 24

/** One chat: what was said, and the field to go on. */
export function ChatView({ id, draft, onDraft, hidden, onLive }: Props) {
  const { view, connected, gone, loadEarlier } = useChat(id)
  const { state } = view
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  const lastCard = useRef<HTMLElement | null>(null)
  const onceSeen = useRef<(() => void) | null>(null)

  useEffect(() => { onLive(id, { state, connected, gone }) }, [id, state, connected, gone, onLive])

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
    el.scrollTop = isNew && card.offsetHeight > el.clientHeight ? card.offsetTop - el.offsetTop : el.scrollHeight
  }
  useLayoutEffect(follow, [view])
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

  const ended = gone || state?.status === 'ended'
  return (
    <div className="chat-view" role="tabpanel" style={{ display: hidden ? 'none' : undefined }}>
      <div className="chat-list" ref={list} onScroll={measure}>
        {view.earlier && (
          <button type="button" className="chat-earlier" disabled={loading} onClick={() => { void showEarlier() }}>
            Earlier messages
          </button>
        )}
        {error && <p className="terminal-error" role="alert">{error}</p>}
        <ChatItems
          items={view.items} onFold={measure}
          showQuestion={question => (
            <ChatQuestion
              chatId={id} question={question} over={ended} onFold={measure} card={draft.cards[question.id] ?? NO_CARD}
              onCard={change => onDraft(id, now => (
                { ...now, cards: { ...now.cards, [question.id]: change(now.cards[question.id] ?? NO_CARD) } }
              ))}
            />
          )}
        />
      </div>
      <p className="sr-only" role="status" aria-label="Questions">{ended ? '' : newsOf(view.items)}</p>
      <p className="chat-status" role="status" aria-label="Chat">{statusText(state, connected, ended)}</p>
      {ended
        ? <Unsent texts={[...(state?.queue ?? []).map(message => message.text), draft.text]} />
        : state && <ChatComposer id={id} state={state} draft={draft} onDraft={change => onDraft(id, change)} />}
    </div>
  )
}

function statusText(state: ChatState | null, connected: boolean, ended: boolean): string {
  if (ended) return `This chat has ended.${state?.reason ? ` ${state.reason}` : ''}`
  if (!connected) return state ? 'Connection lost. Trying again…' : 'Connecting…'
  switch (state?.status) {
    case 'starting': return 'Claude is starting…'
    case 'working': return 'Claude is working…'
    case 'asking': return 'Claude is waiting for your answer.'
    default: return ''
  }
}

/** What a screen reader says when a question comes. */
function newsOf(items: ChatItem[]): string {
  const open = items.flatMap(item => (item.t === 'question' && item.question.state === 'open' ? [item.question] : []))
  if (open.length === 0) return ''
  const newest = visible(open[open.length - 1].title, true)
  return open.length === 1 ? newest : `${open.length} questions are open. The newest: ${newest}`
}

/** The owner's words that an ended chat did not take, to be copied. */
function Unsent({ texts }: { texts: string[] }) {
  const written = texts.filter(text => text.trim())
  if (written.length === 0) return null
  return (
    <div className="chat-unsent">
      <div className="chat-who">Not sent</div>
      {written.map((text, i) => <div key={i} className="chat-text">{text}</div>)}
    </div>
  )
}
