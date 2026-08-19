import { useEffect, useRef, useState } from 'react'
import * as api from '../lib/api'
import { EnvModal } from './EnvModal'
import {
  allStepCommands, failureLabel, HAND_OFF_NOTE, progressLabel, statusLabel,
  stepCommand, toggleAction, toggleLabel,
} from '../lib/services'
import type { EnvFile, Service } from '../types'

const COLLAPSE_KEY = 'eyeball.services.open'

// Matches the server's SSE poll cadence, so an open log pane is never
// more stale than the status dot beside it.
const LOG_REFRESH_MS = 2000

// `localStorage` throws rather than returning null/no-oping in some
// browsers and privacy modes (Safari private browsing historically, or any
// context where storage is blocked by policy). Reading it in a useState
// initialiser or writing it in an effect runs during render with no error
// boundary around this component in App.tsx, so an unguarded call turns a
// cosmetic "remember whether the strip is collapsed" preference into a
// blank dashboard. A failure to read just means "start expanded"; a
// failure to write just means the preference doesn't persist this session
// — neither is worth surfacing to the human.
function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSE_KEY) !== 'closed'
  } catch {
    return true
  }
}

function writeCollapsed(open: boolean) {
  try {
    window.localStorage.setItem(COLLAPSE_KEY, open ? 'open' : 'closed')
  } catch {
    // Nothing to do — see the comment above readCollapsed.
  }
}

interface Props {
  services: Service[]
  error: string | null
  onChanged: () => void
}

/**
 * The app under review, and the two things a human wants from it: a
 * button, and the truth about whether it is running.
 *
 * The buttons column and the tabs both list every service on purpose —
 * the column is for acting without losing your place, the tab is for
 * reading. Acting on a service focuses its tab, so you end up looking at
 * the logs of the thing you just clicked.
 */
export function ServicesStrip({ services, error, onChanged }: Props) {
  const [open, setOpen] = useState(readCollapsed)
  const [selected, setSelected] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const [showLogs, setShowLogs] = useState(false)
  const [logs, setLogs] = useState<string | null>(null)

  // The strip owns the env file so the modal can stay presentational — a
  // modal that fetched for itself would render nothing but a spinner to a
  // static test, and there is no DOM environment here to drive it.
  const [envFor, setEnvFor] = useState<string | null>(null)
  const [envFile, setEnvFile] = useState<EnvFile | null>(null)
  const [envError, setEnvError] = useState<string | null>(null)
  const [envBusy, setEnvBusy] = useState(false)

  // Which opening of the modal is the current one, readable synchronously
  // from inside an in-flight async call — a plain closure over `envFor`
  // would only ever see the value from the render that started the
  // request. Close is not disabled while busy, so opening service A,
  // closing, then opening service B is reachable mid-fetch or mid-write;
  // without this a late response for A would paint A's path and entries
  // under B's name. Same shape as the start-epoch guard in supervisor.py:
  // capture identity at the start of an attempt, compare it when the
  // attempt resolves, drop the result if it no longer matches.
  //
  // A counter rather than the service's name, because the name repeats:
  // closing service A and reopening A while a write is still in flight
  // would match on name and let the stale answer through.
  const envEpochRef = useRef(0)

  function closeEnv() {
    envEpochRef.current += 1
    setEnvFor(null)
    setEnvFile(null)
    setEnvError(null)
    setEnvBusy(false)
  }

  async function openEnv(name: string) {
    const epoch = (envEpochRef.current += 1)
    setEnvFor(name)
    setEnvFile(null)
    setEnvError(null)
    setEnvBusy(false)
    try {
      const file = await api.fetchEnv(name)
      if (envEpochRef.current !== epoch) return // the modal moved on
      setEnvFile(file)
    } catch (e) {
      if (envEpochRef.current !== epoch) return
      setEnvError(e instanceof Error ? e.message : 'could not read the env file')
    }
  }

  async function writeEnv(name: string, action: () => Promise<EnvFile>) {
    const epoch = envEpochRef.current
    setEnvBusy(true)
    setEnvError(null)
    try {
      // Every write answers with the fresh file, so the revision advances
      // and a modal left open keeps working without a reload.
      const file = await action()
      if (envEpochRef.current !== epoch) return
      setEnvFile(file)
    } catch (e) {
      if (envEpochRef.current !== epoch) return
      setEnvError(e instanceof Error ? e.message : 'could not write the env file')
      // Re-read so a refused write shows what is actually on disk now.
      try {
        const file = await api.fetchEnv(name)
        if (envEpochRef.current === epoch) setEnvFile(file)
      } catch { /* keep the error */ }
    } finally {
      // Guarded too: a write for the modal the human just closed must not
      // clear the busy flag on the one they opened next. Closing and
      // opening both reset it, so nothing is left stuck.
      if (envEpochRef.current === epoch) setEnvBusy(false)
    }
  }

  const active =
    services.find(s => s.name === selected) ?? services[0] ?? null
  // A primitive stand-in for `active?.failure` in the effect below.
  // `refreshServices` re-parses services.json on every SSE tick, so
  // `active.failure` is a fresh object each time even when nothing about
  // the failure changed — an object in a dependency array never satisfies
  // `Object.is`, so the effect would re-run, and re-open a log the human
  // just closed, on every unrelated services refresh while a failure sits
  // active.
  const activeFailed = !!active?.failure

  useEffect(() => {
    writeCollapsed(open)
  }, [open])

  // A log belongs to the service it was read from.
  useEffect(() => {
    setShowLogs(false)
    setLogs(null)
  }, [active?.name])

  // ...and it opens itself when a service dies, or when a step in its
  // sequence fails. "exited 1" or "step 2 of 3 failed" with the reason one
  // click away is the case this panel exists for. Written as its own
  // effect so it can only ever open the log — folding it into the reset
  // above would slam shut a log the human opened, every time a status
  // changed underneath them.
  useEffect(() => {
    if (active?.state === 'exited' || activeFailed) setShowLogs(true)
  }, [active?.name, active?.state, activeFailed])

  // Reads once on open and then on its own two-second timer. The SSE tick
  // cannot drive this: `event: services` is pushed only when the status
  // fingerprint MOVES, and the fingerprint deliberately excludes everything
  // that changes continuously — so a service that has settled at `up` emits
  // no frames at all, and a log driven by them would freeze on the startup
  // banner for as long as the server keeps running. Watching a live dev
  // server's log while you click around is the thing this pane is for.
  //
  // The interval is cleared when the disclosure closes, when the selected
  // service changes, and on unmount — all three fall out of the dependency
  // list plus the cleanup. `services` is deliberately NOT a dependency: it
  // would tear down and rebuild the timer on every snapshot for no gain.
  useEffect(() => {
    if (!showLogs || !active) return
    const name = active.name
    let cancelled = false
    const read = () => {
      api.fetchServiceLogs(name)
        .then(text => { if (!cancelled) setLogs(text || '(nothing logged yet)') })
        .catch(() => { if (!cancelled) setLogs('could not load the log') })
    }
    read()
    const timer = window.setInterval(read, LOG_REFRESH_MS)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [showLogs, active?.name])

  async function copy(text: string, key: string) {
    try {
      await window.navigator.clipboard.writeText(text)
      setCopied(key)
      window.setTimeout(() => setCopied(null), 1500)
    } catch {
      setFailure('could not copy — select the command and copy it by hand')
    }
  }

  async function toggle(service: Service) {
    setSelected(service.name)
    setFailure(null)
    const action = toggleAction(service)
    // The row renders a note instead of a button in this case, so a click
    // cannot normally arrive here — and there is nothing to send if one
    // does. See `toggleAction`.
    if (action === 'none') return
    // Defense in depth alongside the `disabled` attribute on the button
    // that dispatched this: React flushes that synchronously within a
    // discrete click handler, so a second click landing before it commits
    // is very unlikely, but this is the most-clicked control in the strip
    // and the supervisor's own per-name lock is one hop away. Scoped to
    // this service's name, not busy-in-general — two services must stay
    // independently controllable, and only start/stop are mutations worth
    // gating; copy is never in flight so it has nothing to guard against.
    if (busy === service.name) return
    setBusy(service.name)
    try {
      if (action === 'start') await api.startService(service.name)
      else await api.stopService(service.name)
      onChanged()
    } catch (e) {
      setFailure(e instanceof Error ? e.message : 'could not change the service')
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="services">
      <div className="services-head">
        <button className="link-button" onClick={() => setOpen(v => !v)}>
          {open ? 'Hide services' : `Services (${services.length})`}
        </button>
        {failure && <span className="error">{failure}</span>}
      </div>

      {/* Not gated on `open`: collapsed is a persisted preference, and a
          collapsed strip with a broken services.json would otherwise read
          as `Services (0)` — identical to a repo that declared none. */}
      {error && <p className="services-broken">{error}</p>}

      {open && !error && services.length === 0 && (
        <p className="services-empty">
          No services declared. Ask your coding agent to write
          {' '}<code>.eyeball/services.json</code> — the eyeball skill tells it how.
        </p>
      )}

      {open && !error && services.length > 0 && (
        <div className="services-body">
          <ul className="services-list">
            {services.map(service => {
              const label = toggleLabel(service)
              return (
                <li key={service.name}>
                  <button
                    className={
                      'service-row' +
                      (service.name === active?.name ? ' service-row--on' : '')
                    }
                    onClick={() => setSelected(service.name)}
                  >
                    <span className={`dot dot--${service.state}`} aria-hidden="true" />
                    <span className="service-row-info">
                      <span className="service-name">{service.name}</span>
                      {progressLabel(service) && (
                        <span className="service-progress">{progressLabel(service)}</span>
                      )}
                    </span>
                  </button>
                  {/* No button at all when there is nothing eyeball can do —
                      the guidance goes in the row itself rather than behind a
                      click, since a button that can only apologise is worse
                      than none. */}
                  {label === null ? (
                    <span className="service-hand-off">{HAND_OFF_NOTE}</span>
                  ) : (
                    <button
                      className="button service-toggle"
                      disabled={busy === service.name}
                      onClick={() => toggle(service)}
                    >
                      {label}
                    </button>
                  )}
                  <button
                    className="link-button service-env"
                    onClick={() => openEnv(service.name)}
                  >
                    Edit .env
                  </button>
                </li>
              )
            })}
          </ul>

          {active && (
            <div className="service-detail">
              <div className="service-tabs" role="tablist">
                {services.map(service => (
                  <button
                    key={service.name}
                    role="tab"
                    aria-selected={service.name === active.name}
                    className={
                      'service-tab' +
                      (service.name === active.name ? ' service-tab--on' : '')
                    }
                    onClick={() => setSelected(service.name)}
                  >
                    {service.name}
                  </button>
                ))}
              </div>

              <div className="service-panes">
                <div className="service-status">
                  <p className={`pill pill--${active.state}`}>{statusLabel(active)}</p>
                  {failureLabel(active) && (
                    <p className="service-failure">{failureLabel(active)}</p>
                  )}
                  <dl className="service-facts">
                    <dt>started by</dt>
                    <dd>{active.ours ? 'eyeball' : 'not eyeball'}</dd>
                    {active.url && (
                      <>
                        <dt>url</dt>
                        <dd>
                          <a href={active.url} target="_blank" rel="noreferrer">
                            {active.url}
                          </a>
                        </dd>
                      </>
                    )}
                    {active.pid !== null && (
                      <>
                        <dt>pid</dt>
                        <dd>{active.pid}</dd>
                      </>
                    )}
                    {active.started_at && (
                      <>
                        <dt>since</dt>
                        <dd>{active.started_at}</dd>
                      </>
                    )}
                  </dl>
                  <button className="link-button" onClick={() => setShowLogs(v => !v)}>
                    {showLogs ? 'Hide log' : 'Log'}
                  </button>
                  {showLogs && (
                    <pre className="service-log">{logs ?? 'loading…'}</pre>
                  )}
                </div>

                <div className="service-instructions">
                  {active.instructions && <p>{active.instructions}</p>}
                  <div className="service-sequence">
                    <p className="service-command-label">
                      start
                      <button
                        className="link-button"
                        onClick={() => copy(allStepCommands(active.start), `start:${active.name}`)}
                      >
                        {copied === `start:${active.name}` ? 'Copied' : 'Copy all'}
                      </button>
                    </p>
                    <ol className="service-steps">
                      {active.start.map((s, i) => (
                        <li key={i}>
                          <code>{stepCommand(s)}</code>
                          <button
                            className="link-button"
                            onClick={() => copy(stepCommand(s), `start:${active.name}:${i}`)}
                          >
                            {copied === `start:${active.name}:${i}` ? 'Copied' : 'Copy'}
                          </button>
                        </li>
                      ))}
                    </ol>
                  </div>
                  {active.stop.length > 0 && (
                    <div className="service-sequence">
                      <p className="service-command-label">
                        stop
                        <button
                          className="link-button"
                          onClick={() => copy(allStepCommands(active.stop), `stop:${active.name}`)}
                        >
                          {copied === `stop:${active.name}` ? 'Copied' : 'Copy all'}
                        </button>
                      </p>
                      <ol className="service-steps">
                        {active.stop.map((s, i) => (
                          <li key={i}>
                            <code>{stepCommand(s)}</code>
                            <button
                              className="link-button"
                              onClick={() => copy(stepCommand(s), `stop:${active.name}:${i}`)}
                            >
                              {copied === `stop:${active.name}:${i}` ? 'Copied' : 'Copy'}
                            </button>
                          </li>
                        ))}
                      </ol>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {envFor && (
        <EnvModal
          file={envFile}
          error={envError}
          busy={envBusy}
          onSave={(key, value) => writeEnv(envFor,
            () => api.saveEnvValue({
              name: envFor, revision: envFile?.revision ?? api.ENV_ABSENT, key, value,
            }),
          )}
          onDelete={key => writeEnv(envFor,
            () => api.deleteEnvKey({
              name: envFor, revision: envFile?.revision ?? api.ENV_ABSENT, key,
            }),
          )}
          onClose={closeEnv}
        />
      )}
    </section>
  )
}
