import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { sendMessage, stopChat, takeBack } from '../../lib/chatApi'
import type { ChatState } from '../../lib/chatApi'
import { LockedError } from '../../lib/terminalLock'

interface Props {
  id: string
  state: ChatState
  draft: string
  /** A change to the draft as it is by then, since a request may have taken its time. */
  onDraft: (change: (draft: string) => string) => void
}

/** Where the owner writes, with the messages that wait to be sent. */
export function ChatComposer({ id, state, draft, onDraft }: Props) {
  const [error, setError] = useState<string | null>(null)
  const sending = useRef(false)
  const [taking, setTaking] = useState<string | null>(null)
  const [stopping, setStopping] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)

  const attempt = async (what: () => Promise<void>) => {
    try {
      await what()
      setError(null)
    } catch (e) {
      // When locked, the prompt for the password is the answer.
      if (!(e instanceof LockedError)) setError(e instanceof Error ? e.message : 'That did not work.')
    }
  }

  const send = async () => {
    if (sending.current || !draft.trim()) return
    sending.current = true
    await attempt(async () => {
      await sendMessage(id, draft)
      onDraft(now => (now.startsWith(draft) ? now.slice(draft.length) : now))
    })
    sending.current = false
  }

  const take = async (messageId: string) => {
    setTaking(messageId)
    await attempt(async () => {
      const text = await takeBack(id, messageId)
      onDraft(now => (now.trim() ? `${now}\n\n${text}` : text))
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
      {state.queue.map(message => (
        <div key={message.id} className="chat-waiting">
          <div className="chat-who">
            {/* Between turns only what Stop held is still here. */}
            <span>{state.status === 'idle' ? 'Not sent. It goes out before your next message' : 'Waits for its turn'}</span>
            <button
              type="button" className="link-button" disabled={taking !== null}
              onClick={() => { void take(message.id) }}
            >Take back</button>
          </div>
          <div className="chat-text">{message.text}</div>
        </div>
      ))}
      {error && <p className="terminal-error" role="alert">{error}</p>}
      <div className="chat-write">
        <textarea
          ref={field} rows={2} aria-label="Write to Claude" placeholder="Write to Claude..." value={draft}
          onChange={event => { const text = event.target.value; onDraft(() => text) }}
          onKeyDown={onKeyDown}
        />
        {(state.status === 'working' || state.status === 'asking') && (
          <button type="button" className="button" disabled={stopping} onClick={() => { void stop() }}>Stop</button>
        )}
        <button type="button" className="button" disabled={!draft.trim()} onClick={() => { void send() }}>Send</button>
      </div>
    </div>
  )
}
