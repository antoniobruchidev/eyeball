import { useRef, useState } from 'react'
import { NeedsError, NoAnswerError, toTerminal } from './chatApi'
import type { ChatState } from './chatApi'
import { unsentFact } from './chatDraft'
import { LockedError } from './terminalLock'

type How = NonNullable<Parameters<typeof toTerminal>[1]>
type Tasks = ChatState['background']

/** What the owner is asked before a chat moves. `how`: what was said yes to in this attempt. */
export type MoveAsk =
  | { kind: 'unsent'; text: string; how: How }
  | { kind: 'end_background'; tasks: Tasks; how: How }
  | { kind: 'anyway'; how: How }

/** Why a chat cannot move to a terminal now; null if it can. */
export function whyNotToTerminal({ status, session_id }: ChatState): string | null {
  if (status === 'working' || status === 'asking') return 'Stop Claude or answer it first.'
  return status === 'starting' || session_id === null ? 'Write to Claude first.' : null
}

/** Moves a chat's session to a terminal tab, with the questions that come before it. */
export function useToTerminal({ id, state, draft, onMoved, onTerminal, onChat }: {
  id: string
  state: ChatState | null
  /** What the field holds. */
  draft: string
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

  const move = async (how: How) => {
    if (busy.current) return
    busy.current = true
    setMoving(true)
    setAsk(null)
    setProblem(null)
    try {
      onMoved(await toTerminal(id, how))
    } catch (e) {
      if (e instanceof LockedError) return  // the prompt for the password is the answer
      const needs = e instanceof NeedsError ? e.needs : null
      const details = e instanceof NeedsError ? e.details : {}
      if (needs === 'end_background') setAsk({ kind: needs, tasks: details.background as Tasks, how })
      else if (needs === 'anyway') setAsk({ kind: needs, how })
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

  const begin = () => {
    if (busy.current) return
    const text = unsentFact(state?.queue.length ?? 0, draft.trim() !== '')
    if (text) setAsk({ kind: 'unsent', text, how: {} })
    else void move({})
  }

  const sayYes = () => {
    if (ask?.kind === 'unsent') {
      void move(ask.how)
    } else if (ask?.kind === 'anyway') {
      void move({ ...ask.how, anyway: true })
    } else if (ask) {
      // What began since was not among what the yes is for.
      const now = state?.background ?? []
      if (now.every(task => ask.tasks.some(named => named.id === task.id))) void move({ ...ask.how, end_background: true })
      else setAsk({ ...ask, tasks: now })
    }
  }

  return { ask, moving, problem, setProblem, begin, sayYes, stay: () => setAsk(null) }
}
