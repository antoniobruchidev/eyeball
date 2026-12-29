import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { NoAnswerError, sendMessage, stopChat, takeBack } from '../../lib/chatApi'
import type { ChatState } from '../../lib/chatApi'
import { added } from '../../lib/chatDraft'
import type { Draft } from '../../lib/chatDraft'
import { LockedError } from '../../lib/terminalLock'

interface Props {
  id: string
  state: ChatState
  draft: Draft
  /** A change to the draft as it is by then, since a request may have taken its time. */
  onDraft: (change: (draft: Draft) => Draft) => void
}

/** Where the owner writes, with the messages that wait to be sent. */
export function ChatComposer({ id, state, draft, onDraft }: Props) {
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const busy = useRef(false)  // the same, for a second Enter before the next render
  const [taking, setTaking] = useState<string | null>(null)
  const [stopping, setStopping] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)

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

  const send = async () => {
    const { text } = draft
    if (busy.current || !text.trim()) return
    busy.current = true
    setSending(true)
    await attempt(async () => {
      await sendMessage(id, text)
      onDraft(now => (now.text.startsWith(text) ? { ...now, text: now.text.slice(text.length) } : now))
    }, ' Your message may have arrived: look in the chat before you send it again.')
    busy.current = false
    setSending(false)
  }

  const take = async (message: { id: string; text: string }) => {
    const askedBefore = draft.asked.some(each => each.id === message.id)
    setTaking(message.id)
    // While the answer is awaited it is not among those asked: or it could
    // come into the field twice, by the answer and by the chat's next state.
    onDraft(now => ({ ...now, asked: now.asked.filter(each => each.id !== message.id) }))
    await attempt(async () => {
      try {
        const text = await takeBack(id, message.id)
        onDraft(now => added(now, text))
      } catch (e) {
        if (askedBefore || e instanceof NoAnswerError) {
          onDraft(now => ({ ...now, asked: [...now.asked, { id: message.id, text: message.text }] }))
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
    if (event.key !== 'Enter' || event.shiftKey) return
    // The Enter that ends an input method's word is not one to send. Safari
    // reports it after the composing, with this key code.
    if (event.nativeEvent.isComposing || event.keyCode === 229) return
    event.preventDefault()
    void send()
  }

  return (
    <div className="chat-composer">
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
              <div className="chat-text">{message.text}</div>
            </div>
          ))}
        </div>
      )}
      {error && <p className="terminal-error" role="alert">{error}</p>}
      <div className="chat-write">
        <textarea
          ref={field} rows={2} aria-label="Write to Claude" placeholder="Write to Claude..." value={draft.text}
          onChange={event => { const text = event.target.value; onDraft(now => ({ ...now, text })) }}
          onKeyDown={onKeyDown}
        />
        {(state.status === 'working' || state.status === 'asking') && (
          <button type="button" className="button" disabled={stopping} onClick={() => { void stop() }}>Stop</button>
        )}
        <button
          type="button" className="button" disabled={sending || !draft.text.trim()} onClick={() => { void send() }}
        >{sending ? 'Sending…' : 'Send'}</button>
      </div>
    </div>
  )
}
