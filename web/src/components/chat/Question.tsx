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
        <p>Claude will start in this repo and can run what the repo sets up. Trust it only if you know where it comes from.</p>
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

/** All that the repo would run or allow, whole. */
function WhatStarts({ starts: { hooks, servers, allows } }: { starts: Starts }) {
  const started = [...hooks, ...servers.map(server => `${server.name}: ${server.command}`)]
  if (started.length + allows.length === 0) {
    return <p>Its settings start nothing by themselves, and allow nothing without asking.</p>
  }
  return (
    <>
      <Entries
        about={started.length === 1 ? '1 thing would start:' : `${started.length} things would start:`}
        label="What would start" entries={started}
      />
      <Entries
        about={allows.length === 1 ? 'Its settings change 1 thing:' : `Its settings change ${allows.length} things:`}
        label="What its settings change" entries={allows}
      />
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
