import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { closeChat, GoneError, listChats } from '../../lib/chatApi'
import type { ChatAgent, ChatRow, ChatState } from '../../lib/chatApi'
import { added, isWritten, NO_DRAFT, unsentFact, withWordsAtEnd } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import type { ChatViewState } from '../../lib/chatState'
import { CHAT_CLASS } from '../../lib/hotkeys'
import { hasToken, LockedError, subscribe } from '../../lib/terminalLock'
import { hasFiles } from '../../lib/droppedFiles'
import { useSpeech } from '../../lib/useSpeech'
import { useUploads } from '../../lib/useUploads'
import { visible } from '../../lib/visible'
import { watchChats } from '../../lib/watchChats'
import { UnlockPrompt } from '../UnlockPrompt'
import { ChatView } from './ChatView'
import type { ChatLive } from './ChatView'

/** The window of one agent: each of its running chats is a tab. All of them stay connected,
 * so a tab shows at once that its chat asks something. */
export function ChatPanel({ agent, terminalLock = 'none', voice = false, onAsking, started, onShown, onTerminal }: {
  agent: ChatAgent
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock?: 'none' | 'required' | 'no_password'
  /** Whether the server can turn speech into text. */
  voice?: boolean
  /** Told whether a chat waits for an answer. */
  onAsking?: (asking: boolean) => void
  /** A chat to show the tab of, which the list may not have yet. */
  started?: ChatState | null
  /** Told once `started` is shown. */
  onShown?: () => void
  /** Show the Terminal window on this tab. */
  onTerminal?: (terminalId: string) => void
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
  // The same for what each chat showed last: after a restart of Eyeball it is nowhere else.
  const [views] = useState(() => new Map<string, ChatViewState>())
  const [listError, setListError] = useState<string | null>(null)
  const [closeError, setCloseError] = useState<string | null>(null)
  const closed = useRef(new Set<string>())
  const section = useRef<HTMLElement>(null)
  const [starts, setStarts] = useState(0)  // moves to have the field of the chat shown take the focus

  const adopt = useCallback((fresh: ChatRow[]) => {
    setChats(known => withFresh(known, fresh).filter(chat => !closed.current.has(chat.id)))
  }, [])

  // At once when the lock changes too: a locked device gets no titles.
  useEffect(() => watchChats(agent.id, fresh => {
    setListError(null)
    setListed(true)
    adopt(fresh)
  }, e => setListError(e instanceof Error ? e.message : 'could not list the chats')), [unlocked, adopt, agent.id])

  useEffect(() => {
    setActiveId(current => (chats.some(chat => chat.id === current) ? current : chats.at(-1)?.id ?? null))
  }, [chats])

  const shown = useRef(activeId)
  shown.current = activeId

  // After the effect above, which would otherwise have the last word when the window opens.
  useEffect(() => {
    if (!started) return
    // Off the dock's button, where the first letter typed could be one of the dashboard's shortcuts.
    // And out of the chat that is hidden now: the page would get it.
    const focused = document.activeElement
    const inHidden = started.id !== shown.current && focused?.closest('.chat-view') && section.current?.contains(focused)
    if (!focused || focused === document.body || focused.closest('.dock') || inHidden) {
      section.current?.focus({ preventScroll: true })
      setStarts(n => n + 1)
    }
    setChats(all => (all.some(chat => chat.id === started.id) ? all : [...all, started]))
    setActiveId(started.id)
    onShown?.()
  }, [started, onShown])

  const onLive = useCallback((id: string, now: ChatLive) => setLive(all => ({ ...all, [id]: now })), [])
  const onDraft = useCallback((id: string, change: (draft: Draft) => Draft) => {
    setDrafts(all => ({ ...all, [id]: change(all[id] ?? NO_DRAFT) }))
  }, [])

  const speech = useSpeech(unlocked, (id, words) => onDraft(id, now => withWordsAtEnd(now, words)))

  // Here for all chats: the lock takes a chat's view away while its owner is still choosing.
  const picker = useRef<HTMLInputElement>(null)
  const pickedFor = useRef<string | null>(null)
  const draftsNow = useRef(drafts)
  draftsNow.current = drafts
  const uploads = useUploads({
    unlocked, onDraft, draftOf: id => draftsNow.current[id] ?? NO_DRAFT,
    onPick: id => {
      pickedFor.current = id
      picker.current?.click()
    },
  })

  const tabs = chats.map(chat => ({
    ...tabOf(agent, chat, unlocked ? live[chat.id] : undefined, unlocked),
    writing: isWritten(drafts[chat.id] ?? NO_DRAFT),
    speaking: speech.of(chat.id).busy,
  }))

  // In one place for all chats: a tab that is not shown says nothing itself.
  const news = unlocked ? tabs.flatMap(({ id, label }) => {
    const its = live[id]?.news
    return its ? [id === activeId ? its : `${label}: ${its}`] : []
  }) : []

  const asking = tabs.some(tab => tab.status === 'asking')
  useEffect(() => { if (listed) onAsking?.(asking) }, [listed, asking, onAsking])

  const close = async (tab: Tab) => {
    const question = closingQuestion(agent, tab)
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
    remove(tab.id)
  }

  const remove = (id: string) => {
    closed.current.add(id)
    views.delete(id)
    setChats(all => all.filter(chat => chat.id !== id))
    uploads.drop(id)
    onDraft(id, () => NO_DRAFT)
  }

  /** With its view the focus would go, and the next letter typed would be one of the dashboard's shortcuts. */
  const keepFocus = () => {
    if (section.current?.contains(document.activeElement)) section.current.focus({ preventScroll: true })
  }

  const onMoved = (id: string, terminalId: string) => {
    keepFocus()
    remove(id)
    onTerminal?.(terminalId)
  }

  const onResumed = (id: string, chat: ChatState) => {
    keepFocus()
    const waiting = live[id]?.state?.queue.map(message => message.text) ?? []
    const unsent = [...waiting, drafts[id]?.text ?? ''].filter(text => text.trim())
    onDraft(chat.id, now => unsent.reduce((all, text) => added(all, text), now))
    uploads.move(id, chat.id, live[id]?.state?.queue.flatMap(message => message.files ?? []) ?? [], drafts[id]?.files ?? [])
    onDraft(id, () => NO_DRAFT)
    closed.current.add(id)
    views.delete(id)
    setChats(all => all.filter(each => each.id !== chat.id).map(each => (each.id === id ? chat : each)))
    setActiveId(current => (current === id ? chat.id : current))
    // The ended one is off this window either way; the server only keeps it for others who look on.
    closeChat(id).catch(() => {})
  }

  const goTo = async (id: string) => {
    if (!chats.some(chat => chat.id === id)) {
      try {
        adopt(await listChats(agent.id))
      } catch (e) {
        if (!(e instanceof LockedError)) setListError(e instanceof Error ? e.message : 'could not list the chats')
        return
      }
    }
    if (id !== activeId) keepFocus()
    setActiveId(id)
  }

  return (
    // A file dropped beside a chat would be opened by the browser in place of the dashboard.
    <section
      ref={section} className={CHAT_CLASS} tabIndex={-1}
      onDragOver={event => {
        if (!hasFiles(event.dataTransfer)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'none'
      }}
      onDrop={event => { if (hasFiles(event.dataTransfer)) event.preventDefault() }}
    >
      <input
        ref={picker} type="file" multiple hidden aria-label={`Files for ${agent.name}`}
        onChange={event => {
          const files = [...event.target.files ?? []]
          event.target.value = ''  // or the same file could not be picked twice
          if (pickedFor.current && files.length > 0) uploads.of(pickedFor.current).attach(files)
        }}
      />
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
          {speech.waits && <p>Your recording is kept. Its words come into the chat after you unlock.</p>}
        </div>
      )}
      <p className="sr-only" role="status" aria-label="Questions">{news.join(' ')}</p>
      {unlocked && listed && chats.length === 0 && <p className="window-empty">No chat is open.</p>}
      {unlocked && chats.map(chat => (
        <ChatView
          key={chat.id} agent={agent} id={chat.id} views={views} hidden={chat.id !== activeId} starts={starts}
          draft={drafts[chat.id] ?? NO_DRAFT} onDraft={onDraft} onLive={onLive} terminalLock={terminalLock}
          voice={voice} speech={speech.of(chat.id)} uploads={uploads.of(chat.id)}
          onTerminal={terminalId => onTerminal?.(terminalId)} onChat={chatId => { void goTo(chatId) }}
          onMoved={onMoved} onResumed={onResumed}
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
    ...known.map(chat => now.get(chat.id) ?? { ...chat, status: 'ended' as const, background: [], handoffs: [] }),
    ...fresh.filter(chat => !before.has(chat.id)),
  ]
}

interface Tab {
  id: string
  label: string
  status: ChatRow['status']
  background: string[]
  handoffs: string[]
  /** How many messages wait to be sent. */
  waiting: number
  /** Whether the field holds something. */
  writing: boolean
  /** Whether a recording's words are not in the field yet. */
  speaking: boolean
}

/** By the socket while there is one, else by the list. */
function tabOf(agent: ChatAgent, chat: ChatRow, live: ChatLive | undefined, unlocked: boolean): Omit<Tab, 'writing' | 'speaking'> {
  const now = live?.connected && live.state ? live.state : chat
  const title = now.title ?? live?.state?.title ?? null  // a chat that ended meanwhile was last listed without one
  return {
    id: chat.id,
    label: !unlocked || title === null ? agent.name : title || 'New chat',
    status: live?.gone ? 'ended' : now.status,
    background: now.background.map(task => visible(task.text, true)),
    handoffs: now.handoffs.map(command => visible(command.text, true)),
    waiting: live?.state?.queue.length ?? 0,
  }
}

/** What to ask before a chat is ended; null if nothing would be lost. */
function closingQuestion({ name }: ChatAgent, { status, background, handoffs, waiting, writing, speaking }: Tab): string | null {
  const recording = 'Your recording is not in the field yet.'
  const ended = status === 'ended'
  const facts: string[] = []
  if (status === 'working') facts.push(`${name} is still working.`)
  if (status === 'asking') facts.push(`${name} is waiting for your answer.`)
  if (!ended && background.length > 0) facts.push(`Still running in the background: ${background.join(', ')}.`)
  if (!ended && handoffs.length > 0) facts.push(`${name} would not hear how these commands end: ${handoffs.join(', ')}.`)
  const unsent = unsentFact(waiting, writing)
  if (unsent) facts.push(unsent)
  if (speaking) facts.push(recording)
  return facts.length > 0 ? `${facts.join(' ')} ${ended ? 'Close' : 'End'} it?` : null
}
