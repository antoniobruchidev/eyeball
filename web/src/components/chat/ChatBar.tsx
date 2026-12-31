import { useLayoutEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { changeSettings, stopTask } from '../../lib/chatApi'
import type { ChatAgent, ChatState } from '../../lib/chatApi'
import { LockedError } from '../../lib/terminalLock'
import { whyNotToTerminal } from '../../lib/useToTerminal'
import { visible } from '../../lib/visible'
import { Visible } from './Visible'

type Attempt = (what: () => Promise<void>) => Promise<void>

/** Above a running chat: its branch, mode and model, the way to a terminal, and what runs in the background. It has
 * to be in an element that can hold the focus. */
export function ChatBar({ agent, id, state, connected, moving, speaking, onToTerminal }: {
  agent: ChatAgent
  id: string
  state: ChatState
  /** Without a connection a change would not show here. */
  connected: boolean
  /** On its way to a terminal, or asking about it. */
  moving: boolean
  /** A recording's words are not in the field yet. */
  speaking: boolean
  onToTerminal: () => void
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const { branch, mode, model, background } = state
  const models = state.models.map(each => ({ value: each.value, name: visible(each.name, true) }))
  if (model === null) models.unshift({ value: '', name: 'Default model' })
  else if (!models.some(each => each.value === model)) models.unshift({ value: model, name: visible(model, true) })
  const modes = state.modes.map(({ value, name }) => ({ value, name }))
  if (mode !== null && !modes.some(each => each.value === mode)) modes.unshift({ value: mode, name: visible(mode, true) })
  const about = state.modes.find(each => each.value === mode)?.about
  const why = whyNotToTerminal(agent, state, speaking)

  const attempt: Attempt = async what => {
    try {
      await what()
      setProblem(null)
    } catch (e) {
      // When locked, the prompt for the password is the answer.
      if (!(e instanceof LockedError)) setProblem(e instanceof Error ? e.message : 'That did not work.')
    }
  }

  return (
    // The dashboard's shortcuts, as `p` for pass, are not meant here.
    <div className="chat-head" onKeyDown={event => event.stopPropagation()}>
      <div className="chat-bar">
        {branch && <span className="chat-branch" title={visible(branch, true)}><Visible text={branch} oneLine /></span>}
        {mode !== null && (
          <Setting
            label="Mode" value={mode} off={!connected} attempt={attempt} onPick={value => changeSettings(id, { mode: value })}
            options={modes}
          />
        )}
        {state.models.length > 0 && (
          <Setting
            label="Model" value={model ?? ''} off={!connected} attempt={attempt} onPick={value => changeSettings(id, { model: value })}
            options={models}
          />
        )}
        <button
          type="button" className="link-button" disabled={moving || why !== null} title={why ?? undefined}
          onClick={onToTerminal}
        >Open in terminal</button>
      </div>
      {about && <p className="chat-about">{about}</p>}
      {problem && <p className="terminal-error" role="alert">{problem}</p>}
      {background.length > 0 && (
        <>
          <p className="chat-about">Running in the background:</p>
          <ul className="chat-background" aria-label="Running in the background">
            {background.map(task => <Task key={task.id} text={task.text} attempt={attempt} onStop={() => stopTask(id, task.id)} />)}
          </ul>
        </>
      )}
    </div>
  )
}

/** Shows what the server says, also while a change is on its way: it may be refused. */
function Setting({ label, value, off, options, attempt, onPick }: {
  label: string
  value: string
  off: boolean
  options: { value: string; name: string }[]
  attempt: Attempt
  onPick: (value: string) => Promise<void>
}) {
  const [changing, setChanging] = useState(false)
  const control = useRef<HTMLSelectElement>(null)
  useKeptFocus(control, changing || off)
  return (
    <select
      ref={control} aria-label={label} title={label} value={value} disabled={changing || off}
      onChange={async event => {
        const picked = event.target.value
        setChanging(true)
        await attempt(() => onPick(picked))
        setChanging(false)
      }}
    >
      {options.map(option => <option key={option.value} value={option.value}>{option.name}</option>)}
    </select>
  )
}

function Task({ text, attempt, onStop }: { text: string; attempt: Attempt; onStop: () => Promise<void> }) {
  const [stopping, setStopping] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  useKeptFocus(button, stopping)
  return (
    <li>
      <span><Visible text={text} oneLine /></span>
      <button
        ref={button} type="button" className="link-button" aria-label={`Stop ${visible(text, true)}`} disabled={stopping}
        onClick={async () => {
          setStopping(true)
          await attempt(onStop)
          setStopping(false)
        }}
      >Stop</button>
    </li>
  )
}

/** A control that is off loses the focus, and the next letter typed would be one of the dashboard's shortcuts. So what
 * is around it holds the focus meanwhile. */
function useKeptFocus(control: RefObject<HTMLElement | null>, off: boolean) {
  const holder = useRef<HTMLElement | null>(null)
  useLayoutEffect(() => {
    const element = control.current
    if (off && document.activeElement === element) {
      holder.current = element?.closest<HTMLElement>('[tabindex="-1"]') ?? null
      holder.current?.focus({ preventScroll: true })
    } else if (!off && holder.current) {
      if (document.activeElement === holder.current) element?.focus({ preventScroll: true })
      holder.current = null
    }
  }, [control, off])
}
