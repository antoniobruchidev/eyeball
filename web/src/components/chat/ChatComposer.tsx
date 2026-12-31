import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { ClipboardEvent, KeyboardEvent } from 'react'
import { NeedsError, NoAnswerError, sendMessage, stopChat, takeBack } from '../../lib/chatApi'
import type { ChatAgent, ChatState, SentFile } from '../../lib/chatApi'
import { commandsFor, unknownCommand } from '../../lib/chatCommands'
import { added, isWritten, whyFilesHold, withWords, withWordsAtEnd } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import { pastedFiles } from '../../lib/droppedFiles'
import { CHAT_CLASS } from '../../lib/hotkeys'
import { LockedError } from '../../lib/terminalLock'
import type { Speech } from '../../lib/useSpeech'
import type { ChatUploads } from '../../lib/useUploads'
import { whyNotToTerminal } from '../../lib/useToTerminal'
import { VoiceButton } from '../VoiceButton'
import { DraftFiles, FileNames } from './DraftFiles'
import { Visible } from './Visible'

interface Props {
  agent: ChatAgent
  id: string
  state: ChatState
  draft: Draft
  /** A change to the draft as it is by then, since a request may have taken its time. */
  onDraft: (change: (draft: Draft) => Draft) => void
  /** Whether the server can turn speech into text. */
  voice: boolean
  speech: Speech
  uploads: ChatUploads
  /** Another tab is shown. */
  hidden: boolean
  /** Moves when a chat was started from the dock. */
  starts: number
  /** On its way to a terminal, or asking about it: what were written now could be lost. */
  moving: boolean
  onToTerminal: () => void
}

/** Where the owner writes, with the messages that wait to be sent. */
export function ChatComposer({ agent, id, state, draft, onDraft, voice, speech, uploads, hidden, starts, moving, onToTerminal }: Props) {
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const busy = useRef(false)  // the same, for a second Enter before the next render
  const [taking, setTaking] = useState<string | null>(null)
  const [stopping, setStopping] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const wasIn = useRef(false)  // whether the owner has put the cursor somewhere
  const cursor = useRef<number | null>(null)  // where it goes with the next draft
  const listId = useId()
  const [dismissed, setDismissed] = useState(false)
  const [chosen, setChosen] = useState(0)
  const [refused, setRefused] = useState<string | null>(null)  // a draft that was not sent, for its command

  const possible = commandsFor(draft.text, state.commands)
  const commands = dismissed ? [] : possible
  const at = Math.min(chosen, commands.length - 1)
  const starting = state.status === 'starting'  // it has not said yet which commands it has
  const unknown = refused === draft.text ? unknownCommand(draft.text, state.commands) : null

  // Dismissed is this one word; the next one has its list again.
  if (dismissed && !draft.text.startsWith('/')) setDismissed(false)

  useLayoutEffect(() => {
    if (cursor.current === null) return
    field.current?.setSelectionRange(cursor.current, cursor.current)
    cursor.current = null
  }, [draft.text])

  // Where nothing in this window has the focus but the window itself, writing comes next.
  useEffect(() => {
    if (!hidden && document.activeElement === field.current?.closest(`.${CHAT_CLASS}`)) field.current?.focus()
  }, [hidden, starts])

  const offer = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => { if (unknown) offer.current?.scrollIntoView?.({ block: 'nearest' }) }, [unknown])

  const list = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' })
  }, [at, draft.text])

  const attempt = async (what: () => Promise<void>, ifNoAnswer = '') => {
    try {
      await what()
      setError(null)
    } catch (e) {
      // When locked, the prompt for the password is the answer.
      if (e instanceof LockedError) return
      setError((e instanceof Error ? e.message : 'That did not work.') + (e instanceof NoAnswerError ? ifNoAnswer : ''))
    }
  }

  const write = (text: string, end: number) => {
    cursor.current = end
    onDraft(now => ({ ...now, text }))
  }

  const takeCommand = (name: string) => {
    write(`/${name} `, name.length + 2)
    field.current?.focus()
  }

  const hear = (words: string) => {
    const el = field.current
    if (!el) {  // gone with a lock or the end of the chat
      onDraft(now => withWordsAtEnd(now, words))
      return
    }
    const [start, end] = wasIn.current ? [el.selectionStart, el.selectionEnd] : [el.value.length, el.value.length]
    const { text, cursor: after } = withWords(el.value, words, start, end)
    write(text, after)
    // The owner reads them there next, unless they have gone elsewhere meanwhile.
    if (el.closest('.chat-write')?.contains(document.activeElement)) el.focus()
  }

  const canSend = isWritten(draft) && whyFilesHold(draft.files) === null
  const send = async (anyway = false) => {
    const { text, files } = draft
    if (busy.current || !canSend) return
    if (!anyway && unknownCommand(text, state.commands)) {
      setRefused(text)
      return
    }
    busy.current = true
    setSending(true)
    field.current?.focus()  // a button that is off or gone cannot keep it
    await attempt(async () => {
      try {
        await sendMessage(id, text, files.flatMap(file => file.id ?? []))
      } catch (e) {
        if (e instanceof NeedsError && e.needs === 'files') uploads.lost(e.details.lost as string[])
        throw e
      }
      onDraft(now => ({
        ...now,
        text: now.text.startsWith(text) ? now.text.slice(text.length) : now.text,
        files: now.files.filter(file => !files.some(each => each.key === file.key)),
        filesNote: undefined,
      }))
    }, ' Your message may have arrived: look in the chat before you send it again.')
    busy.current = false
    setSending(false)
  }

  const take = async (message: { id: string; text: string; files?: SentFile[] }) => {
    const askedBefore = draft.asked.some(each => each.id === message.id)
    setTaking(message.id)
    // While the answer is awaited it is not among those asked: or it could
    // come into the field twice, by the answer and by the chat's next state.
    onDraft(now => ({ ...now, asked: now.asked.filter(each => each.id !== message.id) }))
    await attempt(async () => {
      try {
        const { text, files } = await takeBack(id, message.id)
        onDraft(now => added(now, text, files))
      } catch (e) {
        if (askedBefore || e instanceof NoAnswerError) {
          onDraft(now => ({ ...now, asked: [...now.asked, { id: message.id, text: message.text, files: message.files }] }))
        }
        throw e
      }
      field.current?.focus()
    })
    setTaking(null)
  }

  const stop = async () => {
    setStopping(true)
    await attempt(() => stopChat(id))
    setStopping(false)
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (commands.length > 0 && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
      const step = { ArrowDown: 1, ArrowUp: commands.length - 1 }[event.key]
      const taken = event.key === 'Enter' || event.key === 'Tab'
      if (step !== undefined || taken || event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        if (step !== undefined) setChosen((at + step) % commands.length)
        else if (taken) takeCommand(commands[at].name)
        else setDismissed(true)
        return
      }
    }
    if (event.key !== 'Enter' || event.shiftKey) return
    // The Enter that ends an input method's word is not one to send. Safari
    // reports it after the composing, with this key code.
    if (event.nativeEvent.isComposing || event.keyCode === 229) return
    event.preventDefault()
    void send()
  }

  const onPaste = (event: ClipboardEvent) => {
    const files = pastedFiles(event.clipboardData)
    if (files.length === 0) return
    event.preventDefault()
    uploads.attach(files)
  }

  // Off the button, where Enter would open the picker again.
  const attach = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (draft.files.length > 0 && document.activeElement === attach.current) field.current?.focus()
  }, [draft.files.length])

  const canStop = state.status === 'working' || state.status === 'asking'
  const whyNot = whyNotToTerminal(agent, state, speech.busy)
  return (
    <div className="chat-composer" inert={moving}>
      {state.queue.length > 0 && (
        <div className="chat-queue">
          {state.queue.map(message => (
            <div key={message.id} className="chat-waiting">
              <div className="chat-who">
                {/* By Stop, or because the message before it could not be sent. */}
                <span>{message.held ? 'Held back. Goes out with your next message.' : 'Waits for its turn.'}</span>
                <button
                  type="button" className="link-button" disabled={taking !== null}
                  onClick={() => { void take(message) }}
                >Take back</button>
              </div>
              {message.text.trim() && <div className="chat-text">{message.text}</div>}
              <FileNames files={message.files} />
            </div>
          ))}
        </div>
      )}
      {error && <p className="terminal-error" role="alert">{error}</p>}
      {unknown && starting && <p className="chat-about chat-unknown" role="status">{agent.name} is still starting.</p>}
      {unknown && !starting && (
        <div ref={offer} className="chat-unknown">
          <p className="chat-about" role="status">{unknown} works only in a terminal.</p>
          <div className="chat-answers">
            <button type="button" className="button" disabled={whyNot !== null} onClick={onToTerminal}>Open in terminal</button>
            <button type="button" className="button" disabled={sending} onClick={() => { void send(true) }}>Send anyway</button>
          </div>
          {whyNot && <p className="chat-about">{whyNot}</p>}
        </div>
      )}
      <DraftFiles files={draft.files} note={draft.filesNote} uploads={uploads} onRemoved={() => field.current?.focus()} />
      <div className={`chat-write${voice ? ' has-voice' : ''}${canStop ? ' has-stop' : ''}`}>
        {commands.length > 0 && (
          <div
            ref={list} id={listId} role="listbox" aria-label="Commands" className="chat-commands"
            onMouseDown={event => event.preventDefault()}  // the focus stays in the field
          >
            {commands.map(({ name, description }, i) => (
              <div
                key={i} id={`${listId}-${i}`} role="option" aria-selected={i === at} className="chat-command"
                onClick={() => takeCommand(name)}
              >
                <span className="chat-command-name">/<Visible text={name} oneLine /></span>
                {description && <span className="chat-command-about"><Visible text={description} oneLine /></span>}
              </div>
            ))}
          </div>
        )}
        <textarea
          ref={field} rows={2} aria-label={`Write to ${agent.name}`} placeholder={`Write to ${agent.name}...`} value={draft.text}
          aria-autocomplete="list" aria-controls={commands.length > 0 ? listId : undefined}
          aria-activedescendant={commands.length > 0 ? `${listId}-${at}` : undefined}
          onChange={event => { const text = event.target.value; setChosen(0); onDraft(now => ({ ...now, text })) }}
          onKeyDown={onKeyDown} onPaste={onPaste} onFocus={() => { wasIn.current = true; setDismissed(false) }}
          onBlur={() => setDismissed(true)}
        />
        <button
          ref={attach} type="button" className="chat-attach" aria-label="Attach files" title="Attach files" onClick={uploads.pick}
        >📎</button>
        {voice && (
          <VoiceButton
            sessionId={id} onText={hear} onBusy={speech.onBusy} onKeep={speech.onKeep} onLost={speech.onLost}
          />
        )}
        {canStop && (
          <button type="button" className="button chat-stop" disabled={stopping} onClick={() => { void stop() }}>Stop</button>
        )}
        <button
          type="button" className="button chat-send" disabled={sending || !canSend} onClick={() => { void send() }}
        >{sending ? 'Sending…' : 'Send'}</button>
      </div>
    </div>
  )
}
