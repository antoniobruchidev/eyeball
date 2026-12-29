import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { ChatState } from '../../lib/chatApi'
import { LockedError } from '../../lib/terminalLock'
import { useChat } from '../../lib/useChat'
import { ChatComposer } from './ChatComposer'
import { ChatItems } from './ChatItems'

/** What a tab knows of its chat by its socket. */
export interface ChatLive { state: ChatState | null; connected: boolean; gone: boolean }

interface Props {
  id: string
  draft: string
  onDraft: (id: string, change: (draft: string) => string) => void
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

  useEffect(() => { onLive(id, { state, connected, gone }) }, [id, state, connected, gone, onLive])

  const follow = () => {
    if (list.current && atEnd.current) list.current.scrollTop = list.current.scrollHeight
  }
  useLayoutEffect(follow, [view])
  // The list also gets smaller, and has no size at all in a hidden tab or a
  // docked window: what came meanwhile is followed once it has one.
  useEffect(() => {
    if (!list.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(follow)
    observer.observe(list.current)
    return () => observer.disconnect()
  }, [])

  const onScroll = () => {
    const el = list.current
    if (el && el.clientHeight > 0) atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_END
  }

  const showEarlier = async () => {
    setLoading(true)
    setError(null)
    try {
      const add = await loadEarlier()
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
      <div className="chat-list" ref={list} onScroll={onScroll}>
        {view.earlier && (
          <button type="button" className="chat-earlier" disabled={loading} onClick={() => { void showEarlier() }}>
            Earlier messages
          </button>
        )}
        {error && <p className="terminal-error" role="alert">{error}</p>}
        <ChatItems items={view.items} />
      </div>
      <p className="chat-status" role="status" aria-label="Chat">{statusText(state, connected, ended)}</p>
      {ended
        ? <Unsent texts={[...(state?.queue ?? []).map(message => message.text), draft]} />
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

/** The owner's words that an ended chat did not take, to be copied. */
function Unsent({ texts }: { texts: string[] }) {
  const written = texts.filter(text => text.trim())
  if (written.length === 0) return null
  return (
    <div className="chat-composer">
      <div className="chat-who">Not sent</div>
      {written.map((text, i) => <div key={i} className="chat-text">{text}</div>)}
    </div>
  )
}
