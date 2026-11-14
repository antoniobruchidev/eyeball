import { useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import * as api from '../lib/api'
import { EnvModal } from './EnvModal'
import { useGatedAction } from './useGatedAction'
import {
  failureLabel, HAND_OFF_NOTE, progressLabel, statusLabel, toggleAction,
  toggleLabel,
} from '../lib/services'
import { useServiceLog } from '../lib/useServiceLog'
import type { EnvFile, Service } from '../types'

interface Props {
  services: Service[]
  error: string | null
  onChanged: () => void
  /** Services whose log is out in its own window. */
  detached?: string[]
  onDetach?: (name: string) => void
  onAttach?: (name: string) => void
  /** The tester's view: status and logs, nothing that acts or reveals the host. */
  readOnly?: boolean
}

/**
 * The app under review, and the two things a human wants from it: a
 * button, and the truth about whether it is running.
 *
 * The buttons column and the tabs both list every service on purpose —
 * the column is for acting without losing your place, the tab is for
 * reading. Acting on a service focuses its tab, so you end up looking at
 * the log of the thing you just clicked.
 */
export function ServicesStrip({
  services, error, onChanged, detached = [], onDetach, onAttach, readOnly = false,
}: Props) {
  const [selected, setSelected] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)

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

  // Start, stop and the env file are gated behind the terminal lock on a
  // remote device: a refusal shows the password prompt and retries once.
  // One gate for the toggle (its prompt sits in the strip's head) and one
  // for the env modal (its prompt sits inside the modal).
  const toggleGate = useGatedAction()
  const envGate = useGatedAction()

  function closeEnv() {
    envEpochRef.current += 1
    envGate.reset()
    setEnvFor(null)
    setEnvFile(null)
    setEnvError(null)
    setEnvBusy(false)
  }

  function openEnv(name: string) {
    const epoch = (envEpochRef.current += 1)
    envGate.reset()
    setEnvFor(name)
    setEnvFile(null)
    setEnvError(null)
    setEnvBusy(false)
    envGate.run(
      () => api.fetchEnv(name),
      file => {
        if (envEpochRef.current !== epoch) return // the modal moved on
        setEnvFile(file)
      },
      e => {
        if (envEpochRef.current !== epoch) return
        setEnvError(e instanceof Error ? e.message : 'could not read the env file')
      },
    )
  }

  function writeEnv(name: string, action: () => Promise<EnvFile>) {
    const epoch = envEpochRef.current
    setEnvBusy(true)
    setEnvError(null)
    // A write the lock refused stays busy while the password prompt is up:
    // it is still waiting to land, and the modal only drops a typed draft
    // on a busy -> idle transition with no error, which would read as a
    // save that never happened. Closing the modal resets busy.
    envGate.run(
      // Every write answers with the fresh file, so the revision advances
      // and a modal left open keeps working without a reload.
      action,
      file => {
        // Guarded: a write for the modal the human just closed must not
        // touch the one they opened next. Closing and opening both reset
        // busy, so nothing is left stuck.
        if (envEpochRef.current !== epoch) return
        setEnvFile(file)
        setEnvBusy(false)
      },
      e => {
        if (envEpochRef.current !== epoch) return
        setEnvError(e instanceof Error ? e.message : 'could not write the env file')
        // Re-read so a refused write shows what is actually on disk now.
        api.fetchEnv(name)
          .then(file => { if (envEpochRef.current === epoch) setEnvFile(file) })
          .catch(() => { /* keep the error */ })
          .finally(() => { if (envEpochRef.current === epoch) setEnvBusy(false) })
      },
    )
  }

  const active =
    services.find(s => s.name === selected) ?? services[0] ?? null

  const activeDetached = active !== null && detached.includes(active.name)
  // Read by the detached window instead while it is out.
  const noLog = active !== null && active.has_logs === false
  const logs = useServiceLog(active && !activeDetached && !noLog ? active.name : null)

  function toggle(service: Service) {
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
    const name = service.name
    toggleGate.run(
      // Busy only while a request is in flight, so the button is usable
      // again while the password prompt waits; the retry sets it again.
      async () => {
        setBusy(name)
        try {
          return action === 'start' ? await api.startService(name) : await api.stopService(name)
        } finally {
          setBusy(null)
        }
      },
      () => onChanged(),
      e => setFailure(e instanceof Error ? e.message : 'could not change the service'),
    )
  }

  return (
    <section className="services">
      <div className="services-head">
        {failure && <span className="error">{failure}</span>}
        {toggleGate.prompt}
      </div>

      {error && <p className="services-broken">{error}</p>}

      {!error && services.length === 0 && (
        <p className="services-empty">
          No services declared. Ask your coding agent to write
          {' '}<code>.eyeball/services.json</code> — the eyeball skill tells it how.
        </p>
      )}

      {!error && services.length > 0 && (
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
                  {!readOnly && (
                    <>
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
                    </>
                  )}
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
                    {!readOnly && (
                      <>
                        <dt>started by</dt>
                        <dd>{active.ours ? 'eyeball' : 'not eyeball'}</dd>
                      </>
                    )}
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
                    {!readOnly && active.pid !== null && (
                      <>
                        <dt>pid</dt>
                        <dd>{active.pid}</dd>
                      </>
                    )}
                    {!readOnly && active.started_at && (
                      <>
                        <dt>since</dt>
                        <dd>{active.started_at}</dd>
                      </>
                    )}
                  </dl>
                </div>

                <div className="service-logs">
                  <div className="service-log-head">
                    <p className="service-log-label">log</p>
                    {onDetach && !activeDetached && (
                      <button
                        className="link-button service-log-detach"
                        title="Open this log in its own window"
                        onClick={() => onDetach(active.name)}
                      >
                        Detach ⇱
                      </button>
                    )}
                  </div>
                  {/* Always open, and always the selected tab's. The pane
                      it replaced listed the commands for launching this
                      service by hand — a leftover from before eyeball ran
                      the sequences itself, and never the thing you want to
                      read when a tab says `exited 1`. */}
                  {activeDetached ? (
                    <p className="service-log service-log--away">
                      This log is in its own window.{' '}
                      {onAttach && (
                        <button className="link-button" onClick={() => onAttach(active.name)}>
                          Bring it back
                        </button>
                      )}
                    </p>
                  ) : noLog ? (
                    <p className="service-log service-log--away">No log for this service.</p>
                  ) : (
                    <pre className="service-log">{logs ?? 'loading…'}</pre>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* On document.body, not here: inside a floating window the modal
          would inherit the window's zoom and be stacked within that
          window's layer, so a window raised by a hotkey covered it. */}
      {envFor && createPortal(
        <EnvModal
          file={envFile}
          error={envError}
          busy={envBusy}
          prompt={envGate.prompt}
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
        />,
        document.body,
      )}
    </section>
  )
}
