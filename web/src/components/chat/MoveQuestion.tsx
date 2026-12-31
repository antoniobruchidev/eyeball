import type { ChatAgent } from '../../lib/chatApi'
import type { MoveAsk } from '../../lib/useToTerminal'
import { Question } from './Question'
import { Visible } from './Visible'

const LABEL = 'Open in terminal?'

/** What has to be answered before a chat moves to a terminal. */
export function MoveQuestion({ agent, ask, onYes, onStay }: { agent: ChatAgent; ask: MoveAsk; onYes: () => void; onStay: () => void }) {
  const common = { label: LABEL, no: 'Stay', onYes, onCancel: onStay }
  switch (ask.kind) {
    case 'unsent':
      return (
        <Question key="unsent" yes="Go on" {...common}>
          <p>{ask.text} In the terminal that is lost.</p>
        </Question>
      )
    case 'end_background':
      return (
        // By what it names too: a longer list is a new question.
        <Question
          key={[...ask.tasks, ...ask.handoffs].map(each => each.id).join()}
          yes={ask.tasks.length === 0 && ask.handoffs.length > 0 ? 'Open anyway' : 'End and open'} {...common}
        >
          <Named about={`This ends what ${agent.name} still runs in the background:`} each={ask.tasks} />
          <Named about={`${agent.name} would not hear how these commands end:`} each={ask.handoffs} />
        </Question>
      )
    case 'anyway':
      return (
        <Question key="anyway" yes="Open anyway" {...common}>
          <p>This {agent.id === 'codex' ? 'Codex session' : 'session'} seems to be open in another terminal or dashboard. Open it in a new terminal anyway?</p>
        </Question>
      )
  }
}

function Named({ about, each }: { about: string; each: { id: string; text: string }[] }) {
  if (each.length === 0) return null
  return (
    <>
      <p>{about}</p>
      <ul className="chat-background">
        {each.map(({ id, text }) => <li key={id}><span><Visible text={text} oneLine /></span></li>)}
      </ul>
    </>
  )
}
