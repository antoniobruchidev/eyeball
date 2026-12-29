import type { MoveAsk } from '../../lib/useToTerminal'
import { Question } from './Question'
import { Visible } from './Visible'

const LABEL = 'Open in terminal?'

/** What has to be answered before a chat moves to a terminal. */
export function MoveQuestion({ ask, onYes, onStay }: { ask: MoveAsk; onYes: () => void; onStay: () => void }) {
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
        // By the tasks too: a longer list is a new question.
        <Question key={ask.tasks.map(task => task.id).join()} yes="End and open" {...common}>
          <p>This ends what Claude still runs in the background:</p>
          <ul className="chat-background">
            {ask.tasks.map(task => <li key={task.id}><span><Visible text={task.text} oneLine /></span></li>)}
          </ul>
        </Question>
      )
    case 'anyway':
      return (
        <Question key="anyway" yes="Open anyway" {...common}>
          <p>This session seems to be open in another terminal or dashboard. Open it in a new terminal anyway?</p>
        </Question>
      )
  }
}
