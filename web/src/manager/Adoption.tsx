import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import * as api from './api'
import { Command } from './Command'
import { Confirm } from './Confirm'
import { Dialog } from './Dialog'
import { isOpen } from './network'
import { allOf, noticeOf, readDismissed, services, writeDismissed } from './servicesNotice'
import { sessionsWarning } from './sessions'
import type { Adoption, Network, OldService } from './types'
import { useAction } from './useAction'
import type { AdoptionState } from './useAdoption'
import { useLoaded } from './useLoaded'
import { useMachineNetwork, type MachineNetwork } from './useMachineNetwork'

/** How far the batch is. */
function progress({ batch, running, waiting }: Adoption) {
  const total = Object.keys(batch).length
  const left = waiting.filter(unit => unit !== running).length + (running === null ? 0 : 1)
  return { done: Math.max(0, total - left), total }
}

/** A batch that has not begun, or was refused before it did. */
const CHECKING = 'Checking Eyeball services…'
const WERE_MOVING = 'Eyeball services were being moved. Unlock to see how it went.'
/** On another device, before the password: nothing has been read yet. */
const MAY_BE_HERE = 'Existing Eyeball services may be here. Unlock to see them.'

// -- on the page ---------------------------------------------------------------

/** What the page itself says: a move that needs a person, one that goes on or
 * is over, or that there are services to move. */
export function AdoptionNotice({ adoption: { value, locked, moving }, reviewing, onReview, onDismissed, restart }: {
  adoption: AdoptionState
  /** The dialog is open, and tells of the progress itself. */
  reviewing: boolean
  onReview: () => void
  onDismissed: () => void
  /** The button to restart the manager, where there is not one already. */
  restart: ReactNode
}) {
  const [dismissed, setDismissed] = useState(readDismissed)
  const problem = value?.problem ?? null

  let says: string | null = null
  let review = 'Review'
  let mayDismiss = false
  if (value === null) {
    // Nothing is known. On this computer the owner has the settings to look in.
    if (locked && !api.isLoopback(window.location.hostname)) {
      says = MAY_BE_HERE
      review = 'Unlock'
    }
  } else if (problem !== null) {
    // The problem says it all.
  } else if (moving && locked) {
    says = WERE_MOVING
    review = 'Unlock'
  } else if (value.busy) {
    const { done, total } = progress(value)
    says = total === 0 ? CHECKING : `Moving Eyeball services: ${done} of ${total} done`
    review = 'Show'
  } else {
    const notice = noticeOf(value, dismissed)
    // An unread list says nothing of which services are there.
    if (value.units_error !== null && !locked && !notice?.ended) {
      says = `Existing Eyeball services could not be read: ${value.units_error}`
    } else if (notice !== null) {
      mayDismiss = true
      says = !locked ? notice.text
        : notice.ended ? 'The move of Eyeball services is over' : 'Existing Eyeball services were found'
    }
  }

  function dismiss() {
    if (value === null) return
    const now = allOf(value)
    setDismissed(now)
    writeDismissed(now)
    onDismissed()
  }

  return (
    <div className={says === null && problem === null ? undefined : 'manager-warning adopt-banner'}>
      {problem !== null && <p role="alert" className="as-written">{problem}</p>}
      {/* Always there: a region that arrives with its text is not read out. */}
      <div aria-live={reviewing ? 'off' : 'polite'} className="adopt-says">
        {says !== null && <p className="as-written">{says}</p>}
      </div>
      {(says !== null || problem !== null) && (
        <div className="repo-panel-row">
          <button type="button" className="button" onClick={onReview}>{review}</button>
          {mayDismiss && <button type="button" className="button" onClick={dismiss}>Not now</button>}
          {problem !== null && restart}
        </div>
      )}
    </div>
  )
}

// -- the dialog ------------------------------------------------------------------

/** A move that was asked for and not confirmed yet. */
interface Question {
  units: string[]
  /** What was going to happen to them, as JSON. */
  plans: string
  /** For all that can move, and so asked next to that button. */
  all: boolean
  /** Whether their address settings were to become the machine's. */
  whole: boolean
  /** As the server counted them when it refused; undefined before that. */
  found?: { total: number | null; units: Record<string, number | null> }
}

/** Everything about these services but their sessions, which come and go. */
const plansOf = (units: OldService[]) => JSON.stringify(units.map(unit => ({ ...unit, sessions: undefined })))

/** The name of its repo, or its own where two repos have the same. */
function nameOf(service: OldService, all: OldService[]): string {
  const { slug } = service.repo
  return slug !== '' && all.filter(other => other.repo.slug === slug).length === 1 ? slug : service.unit
}

export function AdoptionDialog({ adoption, onClose }: { adoption: AdoptionState; onClose: () => void }) {
  const { value, problem, locked, accepted, forMachine } = adoption
  const action = useAction(adoption.refresh)
  const [question, setQuestion] = useState<Question | null>(null)
  const [outdated, setOutdated] = useState(false)
  const live = useRef<HTMLDivElement>(null)

  // While an action waits for the password, its prompt is the one to show.
  const showing = value !== null && !(locked && !action.pending)
  const units = value?.units ?? []
  const open = showing && !value.busy && value.problem === null && value.manager_service.ready
  const mayMove = (service: OldService) => service.blocked === null && service.drops.every(line => accepted.has(line))
  const asked = units.filter(({ unit }) => question?.units.includes(unit))

  const common = value?.common_network ?? null
  const machine = useMachineNetwork(showing && common !== null ? JSON.stringify(common) : null)
  // Not without knowing what they replace.
  const whole = common !== null && machine.now !== null && forMachine === JSON.stringify(common)

  // A question is about what was on screen when it was asked. The manager is
  // busy also while it looks whether to refuse: then it waits, out of sight.
  if (question !== null && !(showing && value.busy)) {
    const changed = plansOf(asked) !== question.plans || whole !== question.whole
    if (changed || !open || !asked.every(mayMove)) {
      setQuestion(null)
      setOutdated(changed && open)
    }
  }

  // What had the focus may have gone, or be a button that cannot be used now.
  useEffect(() => {
    const at = document.activeElement
    if (at === null || at === document.body || at.matches(':disabled')) live.current?.focus()
  })

  if (!showing) {
    return (
      <Dialog title="Existing services" onClose={onClose}>
        {locked && adoption.moving && <p className="modal-note">{WERE_MOVING}</p>}
        {locked ? <Unlock load={adoption.load} />
          : problem !== null ? <p className="repo-error" role="alert">{errorCopy(problem)} Trying again.</p>
            : <p className="modal-note">Loading…</p>}
      </Dialog>
    )
  }

  const movable = units.filter(service => service.blocked === null)
  const usable = open && !action.pending

  /** How many sessions the question says there are. */
  function sessionsOf({ unit, sessions }: OldService): number | null {
    const found = question?.found?.units
    return found && Object.hasOwn(found, unit) ? found[unit] : sessions
  }

  function ask(about: OldService[], all: boolean) {
    action.clearError()
    setOutdated(false)
    setQuestion({ units: about.map(({ unit }) => unit), plans: plansOf(about), all, whole })
    // What they replace may have changed since the dialog opened.
    if (common !== null) machine.load()
  }

  function move(question: Question) {
    setQuestion(null)
    const request = {
      units: asked.map(({ unit }) => unit),
      accepted_drops: Object.fromEntries(asked.map(({ unit, drops }) => [unit, drops])),
      sessions: Object.fromEntries(asked.map(service => [service.unit, sessionsOf(service)])),
      ...(whole && common !== null && { use_for_machine: true as const, common_network: common }),
    }
    action.act({
      doing: 'Starting…',
      call: () => api.adopt(request),
      onDone: adoption.markStarted,
      onError: e => {
        if (!(e instanceof api.SessionsError)) return false
        setQuestion({ ...question, found: { total: e.sessions, units: e.units } })
        return true
      },
    })
  }

  const questionShown = question && !value.busy && (
    <Confirm
      // A new question is a new one to read, so focus moves to it.
      key={JSON.stringify([question.found, asked.map(sessionsOf), whole && machine.now])}
      title={asked.length === 1 ? `Adopt ${nameOf(asked[0], units)}?` : `Adopt ${services(asked.length)}?`}
      yes={question.found === undefined ? 'Adopt' : 'Adopt anyway'}
      disabled={whole && machine.loading}
      onYes={() => move(question)}
      onNo={() => setQuestion(null)}
    >
      <Asked asked={asked.map(service => [nameOf(service, units), sessionsOf(service)])}
        found={question.found?.total} whole={whole} replaced={machine.now}
        first={asked.length > 1 && !Object.values(value.results).some(({ moved }) => moved)} />
    </Confirm>
  )
  const untouched = units.length === 0 && !value.busy && value.units_error === null

  return (
    // Escape is not an answer to a question.
    <Dialog title="Existing services" busy={action.sending} unsaved={question !== null} onClose={onClose}>
      <div className="adopt">
        {problem !== null && !locked && (
          <p className="settings-note" role="status">
            {problem instanceof api.NoAnswerError
              ? 'Not connected: the repo manager does not answer. This is what it said last. It does not mean that a move failed.'
              : `This may be out of date. ${errorCopy(problem)}`} Trying again.
          </p>
        )}
        <ManagerService service={value.manager_service} />
        <div aria-live="polite" tabIndex={-1} ref={live} className="adopt-live">
          {action.doing !== null && !value.busy && <p>{action.doing}</p>}
          {outdated && <p>What would happen has changed. Look at it again.</p>}
          {value.problem !== null && <p className="repo-error as-written">{value.problem}</p>}
          {value.busy && <Moving value={value} />}
          <Results value={value} />
        </div>
        <div className="as-written">{action.shown}</div>
        {value.units_error !== null && (
          <p className="repo-error as-written">The services could not be read: {value.units_error}</p>
        )}
        {untouched && <p className="modal-note">No existing Eyeball services to move.</p>}

        {!value.busy && movable.length > 0 && (
          <>
            <p>
              You set these up yourself. The manager can run them instead, on the same ports and with the
              same settings. If the new service does not start, the old one is put back.
            </p>
            <Losses movable={movable} units={units} accepted={accepted} disabled={!usable}
              onChange={adoption.setAccepted} />
            {common !== null && (
              <WholeMachine common={common} machine={machine} checked={whole} disabled={!usable}
                onChange={on => adoption.setForMachine(on ? JSON.stringify(common) : null)} />
            )}
            {movable.length > 1 && (
              <div className="adopt-all">
                <button type="button" className="button" disabled={!usable || !movable.every(mayMove)}
                  aria-describedby={movable.every(mayMove) ? undefined : 'adopt-first'}
                  onClick={() => ask(movable, true)}>
                  Adopt all {movable.length}
                </button>
                {!movable.every(mayMove) && (
                  <span className="repo-note" id="adopt-first">First tick each line above.</span>
                )}
              </div>
            )}
            {question?.all && questionShown}
          </>
        )}

        <ul className="adopt-units">
          {units.map(service => {
            const { unit } = service
            const name = nameOf(service, units)
            const stage = !value.busy ? null
              : unit === value.running ? 'being moved' : value.waiting.includes(unit) ? 'waiting' : null
            return (
              <li key={unit} aria-label={name}>
                <Facts service={service} name={name} network={common === null} />
                {stage !== null && (
                  <p className="repo-state">
                    <span className={`dot dot--${unit === value.running ? 'starting' : 'down'}`} aria-hidden="true" />
                    {stage}
                  </p>
                )}
                {/* While it moves it is in the list of both, which would say so. */}
                {stage === null && service.blocked !== null && (
                  <p className="repo-error as-written">Cannot be moved: {service.blocked}</p>
                )}
                {!value.busy && service.blocked === null && (
                  <div className="adopt-all">
                    <button type="button" className="button" aria-label={`Adopt ${name}`}
                      disabled={!usable || !mayMove(service)} onClick={() => ask([service], false)}>
                      Adopt
                    </button>
                    {!mayMove(service) && <span className="repo-note">First tick what it loses, above.</span>}
                  </div>
                )}
                {question !== null && !question.all && question.units[0] === unit && questionShown}
              </li>
            )
          })}
        </ul>
      </div>
    </Dialog>
  )
}

/** Asks for the password if it takes one; the services come once it is open. */
function Unlock({ load }: { load: () => Promise<void> }) {
  return useLoaded(load).waiting
}

/** Why nothing can be moved, or what to know before. */
function ManagerService({ service: { ready, message, command } }: { service: Adoption['manager_service'] }) {
  if (message === null) return null
  return (
    <div className={ready ? 'settings-note' : 'manager-warning'}>
      <p className="as-written">{ready ? message : `Nothing can be moved yet: ${message}`}</p>
      {command !== null && <Command command={command} />}
    </div>
  )
}

function Moving({ value }: { value: Adoption }) {
  const { done, total } = progress(value)
  const { running, batch } = value
  if (total === 0) {
    return <p className="repo-state"><span className="dot dot--starting" aria-hidden="true" />{CHECKING}</p>
  }
  return (
    <>
      <p className="repo-state">
        <span className="dot dot--starting" aria-hidden="true" />
        <span>
          {running === null ? 'Moving services' : `Moving ${batch[running] ?? running}, or putting it back`}
          {` (${Math.min(done + 1, total)} of ${total})`}
          {running !== null && <code className="adopt-who">{running}</code>}
        </span>
      </p>
      <p className="repo-note">This goes on if you close this window.</p>
    </>
  )
}

function Results({ value: { results, problem } }: { value: Adoption }) {
  const all = Object.entries(results)
  if (all.length === 0) return null
  return (
    <ul className="adopt-results" aria-label="Results">
      {all.map(([unit, { name, moved, message }]) => {
        // Its old service was not kept: that is what the problem is about.
        const stuck = !moved && problem !== null && message === problem
        return (
          <li key={unit}>
            <strong>{name}</strong>{' '}
            <span className={moved ? undefined : 'repo-failed'}>
              {moved ? 'Moved' : stuck ? 'Not finished, see above' : 'Kept the old service:'}
            </span>
            {message !== null && !stuck && <p className="as-written">{message}</p>}
            {name !== unit && <code className="adopt-who">{unit}</code>}
          </li>
        )
      })}
    </ul>
  )
}

/** What the services lose, and what else there is to know, each text once. */
function Losses({ movable, units, accepted, disabled, onChange }: {
  movable: OldService[]
  units: OldService[]
  accepted: ReadonlySet<string>
  disabled: boolean
  onChange: (accepted: ReadonlySet<string>) => void
}) {
  /** Each text with the names of the services that have it. */
  function grouped(textsOf: (service: OldService) => string[]): [string, string][] {
    const found = new Map<string, string[]>()
    for (const service of movable) {
      for (const text of textsOf(service)) {
        found.set(text, [...found.get(text) ?? [], nameOf(service, units)])
      }
    }
    return [...found].map(([text, names]) =>
      [text, names.length > 1 && names.length === movable.length ? `all ${services(names.length)}` : names.join(', ')])
  }
  const drops = grouped(service => service.drops)
  const notes = grouped(service => service.notes)

  function turn(line: string, on: boolean) {
    const now = new Set(accepted)
    if (on) now.add(line)
    else now.delete(line)
    onChange(now)
  }

  return (
    <>
      {drops.length > 0 && (
        <section>
          <h3>What gets lost</h3>
          <p>The manager's own service does not do this. Tick each line to accept that.</p>
          {drops.map(([line, who]) => (
            <label key={line} className="switch">
              <input type="checkbox" checked={accepted.has(line)} disabled={disabled}
                onChange={event => turn(line, event.target.checked)} />
              <span>{line}<span className="adopt-who">{who}</span></span>
            </label>
          ))}
        </section>
      )}
      {notes.length > 0 && (
        <section>
          <h3>Good to know</h3>
          <ul className="adopt-notes">
            {notes.map(([note, who]) => (
              <li key={note}><span>{note}</span><span className="adopt-who">{who}</span></li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

const address = ({ host, allowed_hosts, tls_cert, tls_key }: Network): [string, string][] => ([
  ['Address', host],
  ['Host names', allowed_hosts.join(', ')],
  ['Certificate', tls_cert ?? ''],
  ['Key', tls_key ?? ''],
] satisfies [string, string][]).filter(([, text]) => text !== '')

function List({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="adopt-facts">
      {rows.map(([what, text]) => <div key={what}><dt>{what}</dt><dd>{text}</dd></div>)}
    </dl>
  )
}

/** Whether the machine has any settings of its own to lose. */
const isSet = (network: Network) => isOpen(network) || network.allowed_hosts.length > 0
  || network.tls_cert !== null || network.tls_key !== null

function WholeMachine({ common, machine: { now, loading, load }, checked, disabled, onChange }: {
  common: Network
  machine: MachineNetwork
  checked: boolean
  disabled: boolean
  onChange: (on: boolean) => void
}) {
  return (
    <section>
      <h3>Their address settings</h3>
      <label className="switch">
        <input type="checkbox" checked={checked} disabled={disabled || now === null || loading}
          onChange={event => onChange(event.target.checked)} />
        <span>
          Use these for the whole machine
          <span className="adopt-who">
            For this page and every repo without settings of its own. Otherwise only the repos you move
            here keep them.
          </span>
        </span>
      </label>
      <List rows={address(common)} />
      {now !== null && isSet(now) && (
        <div className="settings-note">
          <p>If you tick this, the machine's current settings will be replaced:</p>
          <List rows={address(now)} />
        </div>
      )}
      {now === null && !loading && (
        <div className="settings-note">
          <p>The machine's current settings could not be read, so this cannot be chosen now.</p>
          <button type="button" className="button" onClick={load}>Try again</button>
        </div>
      )}
    </section>
  )
}

function Facts({ service, name, network }: { service: OldService; name: string; network: boolean }) {
  const { repo, ports, env_names, fragment, was_active } = service
  const options = [
    repo.at_boot && 'starts with the machine', repo.terminal && 'terminal', repo.voice && 'voice',
    repo.tester && 'testers', repo.probe && 'probe',
  ].filter(Boolean).join(', ')
  const rows: [string, string][] = [
    // Not known where the unit could not be read that far.
    ['Ports', ports.some(port => port !== 0) ? ports.join(' and ') : ''],
    ['Options', options],
    ['Variables', env_names.join(', ')],
    ...(network && repo.network !== null ? address(repo.network) : []),
    ['Unit', service.unit],
    ['Unit file', fragment],
  ]
  return (
    <>
      <div className="repo-id">
        <span className="repo-name">{name}</span>
        <span className="repo-note">{was_active ? 'running' : 'stopped'}</span>
        {repo.path !== '' && <span className="repo-path">{repo.path}</span>}
      </div>
      <List rows={rows.filter(([, text]) => text !== '')} />
    </>
  )
}

function sessionsText(sessions: number | null): string {
  if (sessions === null) return 'open terminal sessions and chats cannot be told'
  return `${sessions === 0 ? 'no' : sessions} open terminal ${sessions === 1 ? 'session or chat' : 'sessions or chats'}`
}

/** What will happen, before it does. */
function Asked({ asked, found, whole, replaced, first }: {
  /** The name of each and its sessions; null: they cannot be told. */
  asked: [string, number | null][]
  /** The sessions the server found when it refused; undefined before that. */
  found: number | null | undefined
  whole: boolean
  /** The machine's settings, which go if `whole`. */
  replaced: Network | null
  /** Whether to suggest a first try with one. */
  first: boolean
}) {
  const one = asked.length === 1
  return (
    <>
      {found !== undefined && <p>{sessionsWarning(found)}</p>}
      <p>{one ? 'This will be moved to the manager:' : 'These will be moved to the manager, one after the other:'}</p>
      <ul>
        {asked.map(([name, sessions]) => <li key={name}>{name}: {sessionsText(sessions)}</li>)}
      </ul>
      <p>Terminal sessions and chats in {one ? 'this repo' : 'these repos'} will end, including any Claude session.</p>
      <p>
        {one ? 'It is checked again just before.' : 'Each repo is checked again when its turn comes.'} If
        another terminal or chat was opened there, it stays as it is.
      </p>
      <p>
        {one ? 'Its' : 'Each'} dashboard is gone for a moment and comes back on the same address.
      </p>
      {whole && (
        <p>
          {one ? 'Its' : 'Their'} address settings will be used for the whole machine
          {replaced !== null && isSet(replaced) ? ', in place of these:' : '.'}
        </p>
      )}
      {whole && replaced !== null && isSet(replaced) && <List rows={address(replaced)} />}
      {first && <p>You can also adopt one repo first, to see that it works.</p>}
    </>
  )
}
