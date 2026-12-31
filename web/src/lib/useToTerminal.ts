import { useRef, useState } from 'react'
import { NeedsError, NoAnswerError, toTerminal } from './chatApi'
import type { ChatAgent, ChatState } from './chatApi'
import { unsentFact } from './chatDraft'
import { LockedError } from './terminalLock'

type How = NonNullable<Parameters<typeof toTerminal>[1]>
type Tasks = ChatState['background']

/** What the owner has said yes to in one attempt, with what the questions named. */
interface Said {
  how: How
  draft: string
  queue: string[]
  /** Background work and handed-over commands. */
  lost: string[]
}

/** What the owner is asked before a chat moves. */
export type MoveAsk = { said: Said } & (
  | { kind: 'unsent'; text: string }
  | { kind: 'end_background'; tasks: Tasks; handoffs: Tasks }
  | { kind: 'anyway' }
)

const NOTHING_SAID: Said = { how: {}, draft: '', queue: [], lost: [] }

/** Why a chat cannot move to a terminal now; null if it can. `speaking`: a recording's words are not in the draft yet. */
export function whyNotToTerminal(agent: ChatAgent, { status, session_id }: ChatState, speaking: boolean): string | null {
  if (status === 'working' || status === 'asking') return `Stop ${agent.name} or answer it first.`
  return status === 'starting' || session_id === null ? `Write to ${agent.name} first.`
    : speaking ? 'Your recording is not in the field yet.' : null
}

/** Moves a chat's session to a terminal tab, with the questions that come before it. */
export function useToTerminal({ id, state, draft, speaking, onMoved, onTerminal, onChat }: {
  id: string
  state: ChatState | null
  /** What the field holds. */
  draft: string
  speaking: boolean
  /** The chat has ended, and its session is in this terminal tab. */
  onMoved: (terminalId: string) => void
  /** The session is open in this terminal tab already. */
  onTerminal: (terminalId: string) => void
  /** The session goes on in this other chat. */
  onChat: (chatId: string) => void
}) {
  const [ask, setAsk] = useState<MoveAsk | null>(null)
  const [moving, setMoving] = useState(false)
  const busy = useRef(false)  // the same, for a second click before the next render
  const [problem, setProblem] = useState<string | null>(null)

  const move = async (said: Said) => {
    if (busy.current) return
    busy.current = true
    setMoving(true)
    setAsk(null)
    setProblem(null)
    try {
      onMoved(await toTerminal(id, said.how))
    } catch (e) {
      if (e instanceof LockedError) return  // the prompt for the password is the answer
      const needs = e instanceof NeedsError ? e.needs : null
      const details = e instanceof NeedsError ? e.details : {}
      if (needs === 'end_background') {
        setAsk({ kind: needs, tasks: details.background as Tasks, handoffs: details.handoffs as Tasks, said })
      }
      else if (needs === 'anyway') setAsk({ kind: needs, said })
      else if (needs === 'terminal') onTerminal(details.terminal_id as string)
      else if (needs === 'chat') onChat(details.chat_id as string)
      else {
        setProblem((e instanceof Error ? e.message : 'That did not work.')
          + (e instanceof NoAnswerError ? ' The chat may have moved: look in the Terminal window.' : ''))
      }
    } finally {
      busy.current = false
      setMoving(false)
    }
  }

  /** Moves, unless something would be lost or ended that no question has named. */
  const goOn = (said: Said) => {
    if (busy.current) return
    const queue = state?.queue ?? []
    const tasks = state?.background ?? []
    const handoffs = state?.handoffs ?? []
    const text = unsentFact(queue.length, draft.trim() !== '')
    const named = (draft.trim() === '' || draft === said.draft) && queue.every(message => said.queue.includes(message.id))
    if (speaking) {
      setAsk(null)
      setProblem('Your recording is not in the field yet.')
    } else if (text && !named) {
      setAsk({ kind: 'unsent', text, said: { ...said, draft, queue: queue.map(message => message.id) } })
    } else if (said.how.end_background && ![...tasks, ...handoffs].every(each => said.lost.includes(each.id))) {
      setAsk({ kind: 'end_background', tasks, handoffs, said })
    } else {
      void move(said)
    }
  }

  const sayYes = () => {
    if (!ask) return
    const { said } = ask
    if (ask.kind === 'unsent') goOn(said)
    else if (ask.kind === 'anyway') goOn({ ...said, how: { ...said.how, anyway: true } })
    else {
      const lost = [...ask.tasks, ...ask.handoffs].map(each => each.id)
      goOn({ ...said, how: { ...said.how, end_background: true }, lost })
    }
  }

  return { ask, moving, problem, setProblem, begin: () => goOn(NOTHING_SAID), sayYes, stay: () => setAsk(null) }
}
