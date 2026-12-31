import { Fragment, memo, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { summary, together } from '../../lib/chatActions'
import type { ActionItem, ChatAgent, ChatItem, ChatQuestion, NoteItem, ReplyItem } from '../../lib/chatApi'
import { CopyButton } from '../CopyButton'
import { Markdown } from '../Markdown'
import { ActionInput } from './ActionInput'
import { FileNames } from './DraftFiles'

/** What was said and done, from top to bottom. Everything in it is text. */
export function ChatItems({ agent, items, showQuestion, showOffer, onFold }: {
  agent: ChatAgent
  items: ChatItem[]
  showQuestion: (question: ChatQuestion) => ReactNode
  /** The buttons for what a note offers. */
  showOffer?: (offer: NonNullable<NoteItem['offer']>) => ReactNode
  /** After actions were folded or unfolded, when the page has its new height. */
  onFold?: () => void
}) {
  // By the actions' ids, not by run: a run that others join, at either end, stays open.
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set())
  const folded = useRef(onFold)
  folded.current = onFold
  useLayoutEffect(() => folded.current?.(), [unfolded])
  const fold = (actions: ActionItem[], open: boolean) => setUnfolded(current => {
    const next = new Set(current)
    for (const { id } of actions) {
      if (open) next.add(id)
      else next.delete(id)
    }
    return next
  })

  return together(items).map(entry => {
    if (Array.isArray(entry)) {
      const open = entry.some(action => unfolded.has(action.id))
      return (
        <div key={entry[0].id} className="chat-item chat-actions">
          <button type="button" className="chat-fold" aria-expanded={open} onClick={() => fold(entry, !open)}>
            <span aria-hidden="true">{open ? '▾' : '▸'}</span> {summary(entry)}
          </button>
          {open && entry.map(action => <Action key={action.id} agent={agent} action={action} />)}
        </div>
      )
    }
    switch (entry.t) {
      case 'user':
        return (
          <div key={entry.id} className={`chat-item chat-user chat-user--${entry.from}`}>
            <div className="chat-who">{entry.from === 'eyeball' ? 'From Eyeball' : 'You'}</div>
            {entry.text.trim() && <div className="chat-text">{entry.text}</div>}
            <FileNames files={entry.files} />
          </div>
        )
      case 'reply':
        return <Reply key={entry.id} reply={entry} />
      case 'question':
        return <Fragment key={entry.id}>{showQuestion(entry.question)}</Fragment>
      case 'note':
        return (
          <div key={entry.id} className="chat-item chat-note">
            <p>{entry.text}</p>
            {entry.offer && showOffer?.(entry.offer)}
          </div>
        )
    }
  })
}

// Both memoized: a piece of one reply must not parse all the others again.
const Reply = memo(function Reply({ reply }: { reply: ReplyItem }) {
  return (
    <div className="chat-item chat-reply">
      <Markdown text={reply.text} document copy writing={!reply.done} />
      {reply.done && <div className="chat-reply-foot"><CopyButton text={reply.text} what="reply" /></div>}
    </div>
  )
})

const Action = memo(function Action({ agent, action }: { agent: ChatAgent; action: ActionItem }) {
  return (
    <div className="chat-action">
      <div className="chat-action-head">
        <span>{action.tool}</span>
        {action.failed && <span className="chat-failed">{action.denied ? 'Denied' : 'Failed'}</span>}
      </div>
      <ActionInput agent={agent} tool={action.tool} input={action.input} />
      {action.result
        ? <pre className="chat-box chat-result">{action.result}</pre>
        : <p className="chat-about">{withoutResult(action)}</p>}
    </div>
  )
})

function withoutResult(action: ActionItem): string {
  if (!action.done) return 'Still running.'
  if (action.denied) return 'Was not run.'
  return action.result === null ? 'Did not finish.' : 'No output.'
}
