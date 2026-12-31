import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useStandsStill } from '../../lib/useStandsStill'
import type { StartAsk, Starts } from '../../lib/useStartChat'
import { Visible } from './Visible'

/** A yes or no that stands in the place of something else. The focus goes to the no, and the yes takes no click that was meant
 * for what stood there before. */
export function Question({ label, yes, no = 'Cancel', onYes, onCancel, children }: {
  label: string
  yes: string
  no?: string
  onYes: () => void
  onCancel: () => void
  children: ReactNode
}) {
  const buttons = useRef<HTMLDivElement>(null)
  const still = useStandsStill(buttons)
  const [tooSoon, setTooSoon] = useState(false)
  return (
    <div role="dialog" aria-label={label} className="chat-menu-ask">
      {children}
      <div ref={buttons} className="chat-menu-buttons" onPointerDown={still.press}>
        <button type="button" className="button" data-cancel onClick={onCancel}>{no}</button>
        <button type="button" className="button" onClick={event => (still.counts(event) ? onYes() : setTooSoon(true))}>
          {yes}
        </button>
      </div>
      {tooSoon && <p className="chat-menu-note" role="status">That click came too soon. Click again.</p>}
    </div>
  )
}

/** What has to be answered before a chat starts; the password is asked for elsewhere. */
export function StartQuestion({ ask, onYes, onCancel }: {
  ask: Exclude<StartAsk, { kind: 'unlock' }>
  onYes: () => void
  onCancel: () => void
}) {
  if (ask.kind === 'trust') {
    return (
      <Question key={ask.starts.digest} label="Trust this repo?" yes="Trust this repo" onCancel={onCancel} onYes={onYes}>
        {ask.how.trust && <p>The list has changed since you said yes. Look at it again.</p>}
        <p>{ask.text} Trust it only if you know where it comes from.</p>
        <WhatStarts starts={ask.starts} />
      </Question>
    )
  }
  return (
    <Question key="anyway" label="Continue here anyway?" yes="Continue here" onCancel={onCancel} onYes={onYes}>
      <p>{ask.text}</p>
    </Question>
  )
}

/** How the first line begins if something is missing from the list: `_INCOMPLETE` in the server's `codex_trust.py`. */
const NOT_COMPLETE = '(This list is not complete.'

/** All that the repo would run or allow, whole, and the skills and agents it brings. */
function WhatStarts({ starts: { hooks: listed, servers, allows, changes, brings, missed } }: { starts: Starts }) {
  const incomplete = listed[0]?.startsWith(NOT_COMPLETE) ? listed[0] : null
  const hooks = incomplete === null ? listed : listed.slice(1)
  const started = [...hooks, ...servers.map(server => `${server.name}: ${server.command}`)]
  // A skill that is only there starts nothing: what counts is its header, and whether everything was read.
  const nothing = incomplete === null && started.length + allows.length + missed.length === 0 && brings.every(each => each.does.length === 0)
  const changed = [...allows, ...changes]
  return (
    <>
      {incomplete !== null && <p className="chat-menu-warning"><Visible text={incomplete} /></p>}
      {nothing && <p>Its settings start nothing by themselves, and allow nothing without asking.</p>}
      <Entries
        about={started.length === 1 ? '1 thing would start:' : `${started.length} things would start:`}
        label="What would start" entries={started}
      />
      <Entries
        about={changed.length === 1 ? 'Its settings change 1 thing:' : `Its settings change ${changed.length} things:`}
        label="What its settings change" entries={changed}
      />
      <Brings brings={brings} />
      {missed.map(each => <p key={each}>{each}.</p>)}
    </>
  )
}

const KINDS = [['skill', 'Skill'], ['command', 'Command'], ['agent', 'Agent'], ['workflow', 'Workflow']] as const
const SHOWN = 8

function Brings({ brings }: { brings: Starts['brings'] }) {
  const box = useRef<HTMLDivElement>(null)
  const [all, setAll] = useState(false)
  if (brings.length === 0) return null
  const counts = KINDS.map(([kind]) => [brings.filter(each => each.kind === kind).length, kind] as const)
    .filter(([count]) => count > 0).map(([count, kind]) => `${count} ${kind}${count === 1 ? '' : 's'}`)
  const doing = brings.filter(each => each.does.length > 0).length
  return (
    <>
      <p>
        It brings {[counts.slice(0, -1).join(', '), counts.at(-1)].filter(Boolean).join(' and ')}
        {doing > 0 && `. ${doing} of them ${doing === 1 ? 'may allow or start something once it is' : 'may allow or start something once they are'} used`}:
      </p>
      <div ref={box} role="group" aria-label="Skills and agents it brings" className="chat-menu-starts" tabIndex={0}>
        <ul>
          {(all ? brings : brings.slice(0, SHOWN)).map(({ kind, name, where, does }, i) => (
            <li key={i}>
              <span className="chat-menu-about">{KINDS.find(([each]) => each === kind)?.[1]} </span>
              <Visible text={name} />
              {where && <span className="chat-menu-about"> (<Visible text={where} />)</span>}
              {does.length > 0 && <ul>{does.map((line, j) => <li key={j}><Visible text={line} /></li>)}</ul>}
            </li>
          ))}
        </ul>
      </div>
      {!all && brings.length > SHOWN && (
        <button type="button" className="button chat-menu-more" onClick={() => { setAll(true); box.current?.focus() }}>
          Show all {brings.length}
        </button>
      )}
    </>
  )
}

function Entries({ about, label, entries }: { about: string; label: string; entries: string[] }) {
  if (entries.length === 0) return null
  return (
    <>
      <p>{about}</p>
      {/* A stop for Tab, so that the keys can scroll it. */}
      <div role="group" aria-label={label} className="chat-menu-starts" tabIndex={0}>
        <ul>{entries.map((entry, i) => <li key={i}><Visible text={entry} /></li>)}</ul>
      </div>
    </>
  )
}
