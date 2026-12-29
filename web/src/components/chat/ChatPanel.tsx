import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { closeChat, GoneError } from '../../lib/chatApi'
import type { ChatRow, ChatState } from '../../lib/chatApi'
import { NO_DRAFT } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import { CHAT_CLASS } from '../../lib/hotkeys'
import { hasToken, LockedError, subscribe } from '../../lib/terminalLock'
import { watchChats } from '../../lib/watchChats'
import { UnlockPrompt } from '../UnlockPrompt'
import { ChatView } from './ChatView'
import type { ChatLive } from './ChatView'

/** The Claude window: each running chat is a tab. All of them stay connected,
 * so a tab shows at once that its chat asks something. */
export function ChatPanel({ terminalLock = 'none', onAsking, started, onShown }: {
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock?: 'none' | 'required' | 'no_password'
  /** Told whether a chat waits for an answer. */
  onAsking?: (asking: boolean) => void
  /** A chat to show the tab of, which the list may not have yet. */
  started?: ChatState | null
  /** Told once `started` is shown. */
  onShown?: () => void
}) {
  const holdsToken = useSyncExternalStore(subscribe, hasToken)
  const unlocked = terminalLock === 'none' || holdsToken
  // The server's list, and after it the chats it no longer has: they stay, as
  // ended, until the owner closes them.
  const [chats, setChats] = useState<ChatRow[]>([])
  const [listed, setListed] = useState(false)
  const [activeId, setActiveId] = useState<string | null>(null)
  const [live, setLive] = useState<Record<string, ChatLive>>({})
  // Here and nowhere else, so they outlive a tab change and a lock but not the page.
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [listError, setListError] = useState<string | null>(null)
  const [closeError, setCloseError] = useState<string | null>(null)
  const closed = useRef(new Set<string>())

  // At once when the lock changes too: a locked device gets no titles.
  useEffect(() => watchChats(fresh => {
    setListError(null)
    setListed(true)
    setChats(known => withFresh(known, fresh).filter(chat => !closed.current.has(chat.id)))
  }, e => setListError(e instanceof Error ? e.message : 'could not list the chats')), [unlocked])

  useEffect(() => {
    setActiveId(current => (chats.some(chat => chat.id === current) ? current : chats.at(-1)?.id ?? null))
  }, [chats])

  // After the effect above, which would otherwise have the last word when the window opens.
  useEffect(() => {
    if (!started) return
    setChats(all => (all.some(chat => chat.id === started.id) ? all : [...all, started]))
    setActiveId(started.id)
    onShown?.()
  }, [started, onShown])

  const onLive = useCallback((id: string, now: ChatLive) => setLive(all => ({ ...all, [id]: now })), [])
  const onDraft = useCallback((id: string, change: (draft: Draft) => Draft) => {
    setDrafts(all => ({ ...all, [id]: change(all[id] ?? NO_DRAFT) }))
  }, [])

  const tabs = chats.map(chat => ({
    ...tabOf(chat, unlocked ? live[chat.id] : undefined, unlocked),
    writing: Boolean(drafts[chat.id]?.text.trim()),
  }))

  // In one place for all chats: a tab that is not shown says nothing itself.
  const news = unlocked ? tabs.flatMap(({ id, label }) => {
    const its = live[id]?.news
    return its ? [id === activeId ? its : `${label}: ${its}`] : []
  }) : []

  const asking = tabs.some(tab => tab.status === 'asking')
  useEffect(() => { if (listed) onAsking?.(asking) }, [listed, asking, onAsking])

  const close = async (tab: Tab) => {
    const question = closingQuestion(tab)
    if (question && !window.confirm(question)) return
    try {
      await closeChat(tab.id)
    } catch (e) {
      if (!(e instanceof GoneError)) {
        // When locked, the prompt for the password is the answer.
        if (!(e instanceof LockedError)) setCloseError(e instanceof Error ? e.message : 'could not end that chat')
        return
      }
    }
    setCloseError(null)
    closed.current.add(tab.id)
    setChats(all => all.filter(chat => chat.id !== tab.id))
    onDraft(tab.id, () => NO_DRAFT)
  }

  return (
    <section className={CHAT_CLASS}>
      <div className="terminal-bar">
        <div className="terminal-tabs" role="tablist" aria-label="Chats">
          {tabs.map(tab => (
            <span key={tab.id} role="presentation" className={'chat-tab' + (tab.id === activeId ? ' is-active' : '')}>
              <button
                type="button" role="tab" aria-selected={tab.id === activeId} title={tab.label}
                onClick={() => setActiveId(tab.id)}
              >
                <span className="chat-tab-label">{tab.label}</span>
                {tab.status === 'asking' && <span className="chat-dot" role="img" aria-label="waits for your answer" />}
              </button>
              {unlocked && (
                <button type="button" aria-label={`Close ${tab.label}`} onClick={() => { void close(tab) }}>×</button>
              )}
            </span>
          ))}
        </div>
      </div>
      {listError && <p className="terminal-error" role="alert">{listError}</p>}
      {closeError && <p className="terminal-error" role="alert">{closeError}</p>}
      {!unlocked && (
        <div className="terminal-locked">
          <p>Locked{terminalLock === 'required' ? '. Type the terminal password to continue.' : '.'}</p>
          <UnlockPrompt onUnlocked={() => {}} noPassword={terminalLock === 'no_password'} />
        </div>
      )}
      <p className="sr-only" role="status" aria-label="Questions">{news.join(' ')}</p>
      {unlocked && listed && chats.length === 0 && <p className="window-empty">No chat is open.</p>}
      {unlocked && chats.map(chat => (
        <ChatView
          key={chat.id} id={chat.id} hidden={chat.id !== activeId}
          draft={drafts[chat.id] ?? NO_DRAFT} onDraft={onDraft} onLive={onLive}
        />
      ))}
    </section>
  )
}

/** The known chats as they are now, in their places, then the new ones. */
function withFresh(known: ChatRow[], fresh: ChatRow[]): ChatRow[] {
  const now = new Map(fresh.map(chat => [chat.id, chat]))
  const before = new Set(known.map(chat => chat.id))
  return [
    ...known.map(chat => now.get(chat.id) ?? { ...chat, status: 'ended' as const, background: [] }),
    ...fresh.filter(chat => !before.has(chat.id)),
  ]
}

interface Tab {
  id: string
  label: string
  status: ChatRow['status']
  background: (string | null)[]
  /** How many messages wait to be sent. */
  waiting: number
  /** Whether the field holds something. */
  writing: boolean
}

/** By the socket while there is one, else by the list. */
function tabOf(chat: ChatRow, live: ChatLive | undefined, unlocked: boolean): Omit<Tab, 'writing'> {
  const now = live?.connected && live.state ? live.state : chat
  return {
    id: chat.id,
    label: !unlocked || now.title === null ? 'Claude' : now.title || 'New chat',
    status: live?.gone ? 'ended' : now.status,
    background: now.background.map(task => task.text),
    waiting: live?.state?.queue.length ?? 0,
  }
}

/** What to ask before a chat is ended; null if nothing would be lost. */
function closingQuestion({ status, background, waiting, writing }: Tab): string | null {
  if (status === 'ended') return null
  const facts: string[] = []
  if (status === 'working') facts.push('Claude is still working.')
  if (status === 'asking') facts.push('Claude is waiting for your answer.')
  if (background.length > 0) facts.push(`Still running in the background: ${background.join(', ')}.`)
  const messages = `${waiting} message${waiting === 1 ? '' : 's'}`
  if (waiting > 0 && writing) facts.push(`${messages} and the one you are writing have not been sent.`)
  else if (waiting > 0) facts.push(`${messages} ${waiting === 1 ? 'has' : 'have'} not been sent.`)
  else if (writing) facts.push('Your message has not been sent.')
  return facts.length > 0 ? `${facts.join(' ')} End it?` : null
}
