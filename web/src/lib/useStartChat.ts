import { useRef, useState } from 'react'
import { GoneError, NeedsError, openChat } from './chatApi'
import type { ChatAgent, ChatState } from './chatApi'
import { hasToken, LockedError } from './terminalLock'

/** What `POST /api/chats` is asked: which session, and what the owner has said yes to. */
type How = NonNullable<Parameters<typeof openChat>[1]>

export interface Starts {
  /** What Eyeball says of the list itself, such as that it is not complete. */
  notes?: string[]
  hooks: string[]
  servers: { name: string; command: string }[]
  /** What the repo's settings allow without asking, or loosen. */
  allows: string[]
  /** What else they change. */
  changes: string[]
  /** Its skills, commands, agents and workflows: `does` is what the header of one allows or starts, and those with it come first. */
  brings: { kind: 'skill' | 'command' | 'agent' | 'workflow'; name: string; where: string; does: string[] }[]
  /** What was not looked at for them. */
  missed: string[]
  /** Names this list: a yes is to what it holds. */
  digest: string
}

/** What the owner has to do before a start goes on. */
export type StartAsk =
  | { kind: 'unlock'; then: () => void }
  /** `text`: what the server says of the agent. */
  | { kind: 'trust'; text: string; starts: Starts; how: How }
  | { kind: 'anyway'; text: string; how: How }

/** Starts a chat, or resumes a session, with the questions that come before it. One start at a time. */
export function useStartChat({ agent, terminalLock, onChat, onTerminal, onStopped, onGone }: {
  agent: ChatAgent
  /** `/api/config.terminal_lock`: whether this device must unlock first. */
  terminalLock: 'none' | 'required' | 'no_password'
  onChat: (chat: ChatState) => void
  /** The session is open in this terminal tab. */
  onTerminal: (terminalId: string) => void
  /** There is something to ask or to say instead of a chat. */
  onStopped?: () => void
  /** The session is not there any more. */
  onGone?: () => Promise<void>
}) {
  const [ask, setAsk] = useState<StartAsk | null>(null)
  const [starting, setStarting] = useState(false)
  const busy = useRef(false)  // as `starting`, for a second click before the next render
  const [problem, setProblem] = useState<string | null>(null)

  const stopWith = (next: StartAsk) => {
    setAsk(next)
    onStopped?.()
  }

  const fail = (e: unknown, then: () => void) => {
    if (e instanceof LockedError) {
      stopWith({ kind: 'unlock', then })
    } else {
      setProblem(e instanceof Error ? e.message : `could not start ${agent.name}`)
      onStopped?.()
    }
  }

  const start = async (how: How) => {
    if (busy.current) return
    busy.current = true
    setStarting(true)
    setProblem(null)
    setAsk(null)
    try {
      onChat(await openChat(agent.id, how))
    } catch (e) {
      const needs = e instanceof NeedsError ? e.needs : null
      if (e instanceof NeedsError && needs === 'terminal') {
        onTerminal(e.details.terminal_id as string)
      } else if ((needs === 'trust' || needs === 'anyway') && terminalLock !== 'none' && !hasToken()) {
        // Locked meanwhile: the password first, then the same choice, and the server asks again.
        stopWith({ kind: 'unlock', then: () => { void start(how) } })
      } else if (e instanceof NeedsError && needs === 'trust') {
        stopWith({ kind: 'trust', text: e.message, starts: e.details.starts as Starts, how })
      } else if (e instanceof NeedsError && needs === 'anyway') {
        stopWith({ kind: 'anyway', text: e.message, how })
      } else if (e instanceof GoneError) {
        setProblem('That session is not there any more.')
        onStopped?.()
        await onGone?.()
      } else {
        fail(e, () => { void start(how) })
      }
    } finally {
      busy.current = false
      setStarting(false)
    }
  }

  /** The owner's yes to what is asked, added to those before. */
  const sayYes = () => {
    if (ask?.kind === 'trust') void start({ ...ask.how, trust: ask.starts.digest })
    else if (ask?.kind === 'anyway') void start({ ...ask.how, anyway: true })
  }

  return { ask, setAsk, starting, setStarting, busy, problem, setProblem, fail, start, sayYes }
}
