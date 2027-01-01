import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { answerQuestion, NoAnswerError } from '../../lib/chatApi'
import type { ChatAgent, ChatAnswer, ChatState, ChatQuestion as Question } from '../../lib/chatApi'
import { allowWords, answersOf, choicesOf, lacksWords, outcomeOf, unsentOf } from '../../lib/chatQuestion'
import type { CardDraft } from '../../lib/chatQuestion'
import { formattingHides } from '../../lib/formattingHides'
import { LockedError } from '../../lib/terminalLock'
import { useStandsStill } from '../../lib/useStandsStill'
import { visible } from '../../lib/visible'
import { Markdown } from '../Markdown'
import { ActionInput, OtherFolder, Rest, TextBox } from './ActionInput'
import { ChatChoices } from './ChatChoices'
import { Visible } from './Visible'

interface Props {
  agent: ChatAgent
  modes: ChatState['modes']
  chatId: string
  question: Question
  /** The chat is over, so nothing in it is asked any more. */
  over: boolean
  card: CardDraft
  onCard: (change: (card: CardDraft) => CardDraft) => void
  /** After a card that is over was opened or folded. */
  onFold?: () => void
}

const TOO_SOON = 'That click came too soon after this card moved or came into view, so nothing was sent. Click again.'
const MAY_HAVE_ARRIVED = ' If your answer arrived, this card will show it. If not, answer again.'

/** Something the agent wants to do or to know. What is allowed here runs on the
 * owner's computer, so the card shows all of it, and only the question's own
 * state says what was answered. */
export function ChatQuestion({ agent, modes, chatId, question, over, card, onCard, onFold }: Props) {
  const titleId = useId()
  const group = useRef<HTMLDivElement>(null)
  const [unfolded, setUnfolded] = useState(false)
  const folded = useRef(onFold)
  folded.current = onFold
  const wasUnfolded = useRef(unfolded)
  useLayoutEffect(() => {
    // Not for a new card: the list still has to scroll to that.
    if (wasUnfolded.current !== unfolded) folded.current?.()
    wasUnfolded.current = unfolded
  }, [unfolded])

  const state = over && question.state === 'open' ? 'gone' : question.state
  const open = state === 'open'
  // With the buttons and fields the focus would go too, and the next letter
  // typed would be one of the dashboard's shortcuts.
  const keepFocus = () => group.current?.focus({ preventScroll: true })
  const hadFocus = group.current?.contains(document.activeElement) === true
  const wasOpen = useRef(open)
  useLayoutEffect(() => {
    if (wasOpen.current && !open && hadFocus) keepFocus()
    wasOpen.current = open
  }, [open, hadFocus])

  const title = <Visible text={question.title} oneLine />
  return (
    <div
      ref={group} role="group" aria-labelledby={titleId} tabIndex={-1}
      className={'chat-item chat-question' + (open ? ' is-open' : '')}
    >
      {open ? <p id={titleId} className="chat-question-title">{title}</p> : (
        <button type="button" className="chat-fold" aria-expanded={unfolded} onClick={() => setUnfolded(!unfolded)}>
          <span aria-hidden="true">{unfolded ? '▾' : '▸'}</span> <span id={titleId}>{title}</span>
          <span className="chat-outcome"><Visible text={outcomeOf({ ...question, state })} /></span>
        </button>
      )}
      {open && <OpenCard agent={agent} modes={modes} chatId={chatId} question={question} card={card} onCard={onCard} onSend={keepFocus} />}
      {!open && unfolded && <ClosedCard agent={agent} question={question} />}
      {!open && unsentOf(question, card).map((text, i) => (
        <p key={i} className="chat-about chat-text">Not sent: {text}</p>
      ))}
    </div>
  )
}

function OpenCard({ agent, modes, chatId, question, card, onCard, onSend }: Omit<Props, 'over' | 'onFold'> & { onSend: () => void }) {
  const { kind, always } = question
  const [sending, setSending] = useState(false)
  const busy = useRef(false)  // the same, for a second click before the next render
  const [problem, setProblem] = useState<{ text: string; failed: boolean } | null>(null)
  const [rulesShown, setRulesShown] = useState(false)
  const buttons = useRef<HTMLDivElement>(null)
  const foot = useRef<HTMLDivElement>(null)
  const still = useStandsStill(buttons)

  // At the end of the list there is no room below for what comes up.
  useEffect(() => {
    if (problem || rulesShown) foot.current?.scrollIntoView?.({ block: 'nearest' })
  }, [problem, rulesShown])

  const send = async (event: MouseEvent, answer: ChatAnswer) => {
    if (busy.current) return
    if (!still.counts(event)) {
      setProblem({ text: TOO_SOON, failed: false })
      return
    }
    busy.current = true
    setSending(true)
    setProblem(null)
    onSend()
    try {
      // Once it has arrived the buttons stay off: the chat then shows the question as answered.
      await answerQuestion(chatId, question.id, answer)
    } catch (e) {
      busy.current = false
      setSending(false)
      // When locked, the prompt for the password is the answer.
      if (e instanceof LockedError) return
      const text = e instanceof Error ? e.message : 'That did not work.'
      setProblem({ text: text + (e instanceof NoAnswerError ? MAY_HAVE_ARRIVED : ''), failed: true })
    }
  }
  const button = (words: string, answer: Partial<ChatAnswer> & Pick<ChatAnswer, 'answer'>, ready = true) => (
    <button
      type="button" className="button" disabled={sending || !ready}
      onClick={event => { void send(event, { reason: null, answers: null, ...answer }) }}
    >{words}</button>
  )

  const choices = kind === 'choice' ? choicesOf(question.input) : null
  const answers = choices && answersOf(choices, card.picks)
  const reasonLabel = kind === 'plan' ? 'What to change, if you keep planning' : 'Reason, if you deny'
  return (
    <>
      <About agent={agent} question={question} />
      {choices && (
        <ChatChoices
          choices={choices} picks={card.picks} disabled={sending}
          onPicks={picks => onCard(now => ({ ...now, picks }))}
        />
      )}
      <label className="chat-reason">
        {reasonLabel}
        <textarea
          rows={1} disabled={sending} value={card.reason}
          onChange={event => { const reason = event.target.value; onCard(now => ({ ...now, reason })) }}
        />
      </label>
      {choices && lacksWords(card.picks) && (
        <p className="chat-about">"Your own words" is chosen, but nothing is written there.</p>
      )}
      {planOf(question) !== null && question.mode_after && (
        <p className="chat-about">
          After you approve, the chat goes back to "{modes.find(each => each.value === question.mode_after)?.name ?? question.mode_after}".
        </p>
      )}
      <div ref={foot}>
        <div ref={buttons} onPointerDown={still.press}>
          <div className="chat-answers">
            {kind === 'permission' && button(allowWords(question), { answer: 'allow' })}
            {kind === 'permission' && always && (
              <button
                type="button" className="button" disabled={sending} aria-expanded={rulesShown}
                onClick={() => setRulesShown(!rulesShown)}
              >Always allow...</button>
            )}
            {planOf(question) !== null && button('Approve', { answer: 'allow' })}
            {choices && button('Send', { answer: 'allow', answers }, answers !== null)}
            {button(kind === 'plan' ? 'Keep planning' : 'Deny', { answer: 'deny', reason: card.reason.trim() || null })}
          </div>
          {always && rulesShown && (
            <div className="chat-rules">
              <p className="chat-about">Allows this, and from now on without a question:</p>
              <Rules always={always} />
              {button(always.rules.length === 1 ? 'Set this rule' : 'Set these rules', { answer: 'always' })}
            </div>
          )}
        </div>
        {sending && <p className="chat-about" role="status">Sending your answer…</p>}
        {problem && (
          <p className={problem.failed ? 'chat-failed' : 'chat-about'} role={problem.failed ? 'alert' : 'status'}>{problem.text}</p>
        )}
      </div>
    </>
  )
}

function ClosedCard({ agent, question }: { agent: ChatAgent; question: Question }) {
  const { answer, always, kind, input } = question
  const choices = kind === 'choice' ? choicesOf(input) : null
  return (
    <>
      <About agent={agent} question={question} />
      {choices?.map(choice => (
        <div key={choice.question}>
          <ChatChoices choices={[choice]} picks={[]} />
          {answer?.answers && (
            <p className="chat-text">Your answer: <Visible text={answer.answers[choice.question] ?? ''} /></p>
          )}
        </div>
      ))}
      {always && answer?.answer === 'always' && <Rules always={always} />}
    </>
  )
}

/** All that came with a question, but for the choices that have a place of
 * their own. */
function About({ agent, question }: { agent: ChatAgent; question: Question }) {
  const { kind, tool, input, why, folder } = question
  return (
    <>
      {why && <p className="chat-about">Why this is asked: <span><Visible text={why} /></span></p>}
      {kind === 'permission' && (
        <>
          <p className="chat-about">Tool: <span><Visible text={tool} oneLine /></span></p>
          {folder && <OtherFolder folder={folder} />}
          <ActionInput agent={agent} tool={tool} input={input} />
        </>
      )}
      {kind === 'plan' && <Plan question={question} />}
      {kind === 'choice' && <ChoiceRest agent={agent} input={input} />}
    </>
  )
}

function ChoiceRest({ agent, input }: { agent: ChatAgent; input: Question['input'] }) {
  if (!choicesOf(input)) {
    return (
      <>
        <Rest input={input} />
        <p className="chat-about">This cannot be answered here. Deny it, and {agent.name} can ask in another way.</p>
      </>
    )
  }
  const { questions: _, ...rest } = input
  return <Rest input={rest} />
}

/** Null if there is none to read, and so none to approve. */
function planOf({ kind, input: { plan } }: Question): string | null {
  return kind === 'plan' && typeof plan === 'string' && plan.trim() ? plan : null
}

function Plan({ question }: { question: Question }) {
  const [asWritten, setAsWritten] = useState(false)
  const plan = planOf(question)
  if (plan === null) {
    return (
      <>
        <Rest input={question.input} />
        <p className="chat-about">The plan did not come with this question, so it cannot be approved here.</p>
      </>
    )
  }
  const { plan: _, allowedPrompts, planFilePath: file, ...others } = question.input
  const rest = file === undefined || typeof file === 'string' ? others : { ...others, planFilePath: file }
  const text = visible(plan.replaceAll('\r\n', '\n'))
  const hides = formattingHides(text)
  return (
    <>
      {hides
        ? <p className="chat-about">Shown as written, because formatting could leave out a part of it.</p>
        : (
          <button type="button" className="chat-fold" onClick={() => setAsWritten(!asWritten)}>
            {asWritten ? 'Show formatted' : 'Show as written'}
          </button>
        )}
      {hides || asWritten ? <TextBox text={plan} /> : <Markdown text={text} document copy />}
      {typeof file === 'string' && (
        <p className="chat-about">The plan is in this file: <span><Visible text={file} oneLine /></span></p>
      )}
      <Rest input={rest} />
      {allowedPrompts !== undefined && (
        <>
          <Rest input={{ allowedPrompts }} />
          <p className="chat-about">Approving the plan does not allow these.</p>
        </>
      )}
    </>
  )
}

function Rules({ always }: { always: NonNullable<Question['always']> }) {
  return (
    <>
      {always.rules.map((rule, i) => <TextBox key={i} text={rule} oneLine />)}
      <p className="chat-about">Saved {always.saved}.</p>
    </>
  )
}
