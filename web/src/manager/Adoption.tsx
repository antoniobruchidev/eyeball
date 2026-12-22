import { useEffect, useRef, useState, type ReactNode } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import * as api from './api'
import { Command } from './Command'
import { Confirm } from './Confirm'
import { Dialog } from './Dialog'
import { isOpen } from './network'
import { sessionsWarning } from './sessions'
import type { Adoption, Network, OldService } from './types'
import { useAction } from './useAction'
import type { AdoptionState } from './useAdoption'
import { useLoaded } from './useLoaded'

const DISMISSED = 'eyeball.manager.services-dismissed'

function readDismissed(): string | null {
  try { return localStorage.getItem(DISMISSED) } catch { return null }
}

const services = (count: number) => `${count} ${count === 1 ? 'service' : 'services'}`

/** How far a batch is; after the undoing of a crashed move there is one unit. */
function progress({ results, running, waiting }: Adoption) {
  const done = Object.keys(results).length
  return { done, total: done + (running === null ? 0 : 1) + waiting.filter(unit => unit !== running).length }
}

// -- on the page ---------------------------------------------------------------

/** What the page itself says: a move that needs a person, one that goes on, or
 * that there are services to move. */
export function AdoptionNotice({ adoption: { value, locked }, onReview, onDismissed, restart }: {
  adoption: AdoptionState
  onReview: () => void
  onDismissed: () => void
  /** The button to restart the manager, where there is not one already. */
  restart: ReactNode
}) {
  const [dismissed, setDismissed] = useState(readDismissed)
  if (value === null) return null

  const review = (label = 'Review') => <button type="button" className="button" onClick={onReview}>{label}</button>

  if (value.problem !== null) {
    return (
      <div className="manager-warning">
        <p role="alert" className="as-written">
          {locked ? 'The move of an Eyeball service needs your attention.' : value.problem}
        </p>
        <div className="repo-panel-row">{review()}{restart}</div>
      </div>
    )
  }
  if (value.busy && !locked) {
    const { done, total } = progress(value)
    return (
      <div className="manager-warning adopt-banner">
        <p>Moving Eyeball services: {done} of {total} done</p>
        {review('Show')}
      </div>
    )
  }
  if (value.units_error !== null && !locked) {
    return (
      <div className="manager-problem">
        <p className="as-written" role="status">Existing Eyeball services could not be read: {value.units_error}</p>
        {review()}
      </div>
    )
  }

  // Once all have moved, one may still have left something to do.
  const left = Object.keys(value.results).filter(unit => value.results[unit].message !== null)
  const units = value.units.map(({ unit }) => unit).sort()
  const about = JSON.stringify(units.length > 0 ? units : { left })
  if ((units.length === 0 && left.length === 0) || dismissed === about) return null

  function dismiss() {
    setDismissed(about)
    // Without storage it comes back with the next visit.
    try { localStorage.setItem(DISMISSED, about) } catch { /* as said */ }
    onDismissed()
  }

  let says = 'Your Eyeball services were moved, with something left to do'
  if (units.length > 0) {
    says = locked ? 'Existing Eyeball services were found'
      : `${units.length} existing Eyeball ${units.length === 1 ? 'service' : 'services'} found`
  }
  return (
    <div className="manager-warning adopt-banner">
      <p>{says}</p>
      <div className="repo-panel-row">
        {review()}
        <button type="button" className="button" onClick={dismiss}>Not now</button>
      </div>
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
  /** As the server counted them when it refused; undefined before that. */
  sessions?: number | null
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

  // A question is about what was on screen when it was asked.
  if (question !== null) {
    const changed = plansOf(asked) !== question.plans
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
        {locked ? <Unlock load={adoption.load} />
          : problem !== null ? <p className="repo-error" role="alert">{errorCopy(problem)} Trying again.</p>
            : <p className="modal-note">Loading…</p>}
      </Dialog>
    )
  }

  const movable = units.filter(service => service.blocked === null)
  const common = value.common_network
  const whole = common !== null && forMachine === JSON.stringify(common)
  const usable = open && !action.pending

  function ask(about: OldService[], all: boolean) {
    action.clearError()
    setOutdated(false)
    setQuestion({ units: about.map(({ unit }) => unit), plans: plansOf(about), all })
  }

  function move(question: Question) {
    setQuestion(null)
    const request = {
      units: asked.map(({ unit }) => unit),
      accepted_drops: Object.fromEntries(asked.map(({ unit, drops }) => [unit, drops])),
      // Only what the question told of is confirmed.
      confirm: question.sessions !== undefined || asked.some(({ sessions }) => sessions !== 0),
      ...(whole && { use_for_machine: true as const, common_network: common }),
    }
    action.act({
      doing: 'Starting…',
      call: () => api.adopt(request),
      onError: e => {
        if (!(e instanceof api.SessionsError)) return false
        setQuestion({ ...question, sessions: e.sessions })
        return true
      },
    })
  }

  const questionShown = question && (
    <Confirm
      // A new question is a new one to read, so focus moves to it.
      key={JSON.stringify([question.sessions, asked.map(({ sessions }) => sessions), whole])}
      title={asked.length === 1 ? `Adopt ${nameOf(asked[0], units)}?` : `Adopt ${services(asked.length)}?`}
      yes={question.sessions === undefined ? 'Adopt' : 'Adopt anyway'}
      onYes={() => move(question)}
      onNo={() => setQuestion(null)}
    >
      <Asked asked={asked} units={units} found={question.sessions} whole={whole}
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
          {outdated && <p>What would be moved has changed. Look at it again.</p>}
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
              <WholeMachine key={JSON.stringify(common)} common={common} checked={whole} disabled={!usable}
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
  return (
    <>
      <p className="repo-state">
        <span className="dot dot--starting" aria-hidden="true" />
        <span>
          {value.running === null ? 'Moving services' : <>Moving <code>{value.running}</code>, or putting it back</>}
          {total > 0 && ` (${Math.min(done + 1, total)} of ${total})`}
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
      {all.map(([unit, { moved, message }]) => {
        // Its old service was not kept: that is what the problem is about.
        const stuck = !moved && problem !== null && message === problem
        return (
          <li key={unit}>
            <code>{unit}</code>{' '}
            <span className={moved ? undefined : 'repo-failed'}>
              {moved ? 'Moved' : stuck ? 'Not finished, see above' : 'Kept the old service:'}
            </span>
            {message !== null && !stuck && <p className="as-written">{message}</p>}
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

function WholeMachine({ common, checked, disabled, onChange }: {
  common: Network
  checked: boolean
  disabled: boolean
  onChange: (on: boolean) => void
}) {
  /** The machine's own; 'unknown' if they cannot be had. */
  const [now, setNow] = useState<Network | 'unknown' | null>(null)
  useEffect(() => {
    let gone = false
    api.fetchSettings().then(
      settings => { if (!gone) setNow(settings.network) },
      () => { if (!gone) setNow('unknown') },
    )
    return () => { gone = true }
  }, [])
  const others = now !== null && now !== 'unknown'
    && (isOpen(now) || now.allowed_hosts.length > 0 || now.tls_cert !== null || now.tls_key !== null)

  return (
    <section>
      <h3>Their address settings</h3>
      <label className="switch">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={event => onChange(event.target.checked)} />
        <span>
          Use these for the whole machine
          <span className="adopt-who">
            For this page and every repo without settings of its own. Otherwise only the repos you move
            here keep them.
          </span>
        </span>
      </label>
      <List rows={address(common)} />
      {others && (
        <div className="settings-note">
          <p>If you tick this, the machine's current settings will be replaced:</p>
          <List rows={address(now)} />
        </div>
      )}
      {now === 'unknown' && (
        <p className="settings-note">If the machine has other address settings now, they will be replaced.</p>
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
  if (sessions === null) return 'open terminal sessions cannot be told'
  return `${sessions === 0 ? 'no' : sessions} open terminal ${sessions === 1 ? 'session' : 'sessions'}`
}

/** What will happen, before it does. */
function Asked({ asked, units, found, whole, first }: {
  asked: OldService[]
  units: OldService[]
  /** The sessions the server found when it refused; undefined before that. */
  found: number | null | undefined
  whole: boolean
  /** Whether to suggest a first try with one. */
  first: boolean
}) {
  const one = asked.length === 1
  return (
    <>
      {found !== undefined && <p>{sessionsWarning(found)}</p>}
      <p>{one ? 'This will be moved to the manager:' : 'These will be moved to the manager, one after the other:'}</p>
      <ul>
        {asked.map(service => (
          <li key={service.unit}>{nameOf(service, units)}: {sessionsText(service.sessions)}</li>
        ))}
      </ul>
      <p>Terminal sessions in {one ? 'this repo' : 'these repos'} will end, including any Claude session.</p>
      <p>
        {one ? 'Its' : 'Each'} dashboard is gone for a moment and comes back on the same address.
      </p>
      {whole && <p>{one ? 'Its' : 'Their'} address settings will be used for the whole machine.</p>}
      {first && <p>You can also adopt one repo first, to see that it works.</p>}
    </>
  )
}
