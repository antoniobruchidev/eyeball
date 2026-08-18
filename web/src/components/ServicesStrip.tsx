import { useEffect, useState } from 'react'
import * as api from '../lib/api'
import {
  startCommand, statusLabel, stopCommand, toggleAction, toggleLabel,
} from '../lib/services'
import type { Service } from '../types'

const COLLAPSE_KEY = 'eyeball.services.open'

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

  const active =
    services.find(s => s.name === selected) ?? services[0] ?? null

  useEffect(() => {
    writeCollapsed(open)
  }, [open])

  // A log belongs to the service it was read from.
  useEffect(() => {
    setShowLogs(false)
    setLogs(null)
  }, [active?.name])

  // ...and it opens itself when a service dies. "exited 1" with the
  // reason one click away is the case this panel exists for. Written as
  // its own effect so it can only ever open the log — folding it into the
  // reset above would slam shut a log the human opened, every time a
  // status changed underneath them.
  useEffect(() => {
    if (active?.state === 'exited') setShowLogs(true)
  }, [active?.name, active?.state])

  // `services` is in the dependency list so the tail refreshes whenever the
  // status snapshot does — which is what the SSE tick gives us — without a
  // timer of its own.
  useEffect(() => {
    if (!showLogs || !active) return
    let cancelled = false
    api.fetchServiceLogs(active.name)
      .then(text => { if (!cancelled) setLogs(text || '(nothing logged yet)') })
      .catch(() => { if (!cancelled) setLogs('could not load the log') })
    return () => { cancelled = true }
  }, [showLogs, active?.name, services])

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
    if (action === 'copy-stop') {
      const command = stopCommand(service)
      if (!command) {
        setFailure(
          `${service.name} is running but eyeball did not start it, and no ` +
          `stop command is declared. Stop it where you started it.`,
        )
        return
      }
      await copy(command, `stop:${service.name}`)
      return
    }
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
    <section className={'services' + (open ? '' : ' services--closed')}>
      <div className="services-head">
        <button className="link-button" onClick={() => setOpen(v => !v)}>
          {open ? 'Hide services' : `Services (${services.length})`}
        </button>
        {failure && <span className="error">{failure}</span>}
      </div>

      {open && error && <p className="services-broken">{error}</p>}

      {open && !error && services.length === 0 && (
        <p className="services-empty">
          No services declared. Ask your coding agent to write
          {' '}<code>.eyeball/services.json</code> — the eyeball skill tells it how.
        </p>
      )}

      {open && !error && services.length > 0 && (
        <div className="services-body">
          <ul className="services-list">
            {services.map(service => (
              <li key={service.name}>
                <button
                  className={
                    'service-row' +
                    (service.name === active?.name ? ' service-row--on' : '')
                  }
                  onClick={() => setSelected(service.name)}
                >
                  <span className={`dot dot--${service.state}`} aria-hidden="true" />
                  <span className="service-name">{service.name}</span>
                </button>
                <button
                  className="button service-toggle"
                  disabled={busy === service.name}
                  onClick={() => toggle(service)}
                >
                  {copied === `stop:${service.name}` ? 'Copied' : toggleLabel(service)}
                </button>
              </li>
            ))}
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
                  <p className="service-command-label">start</p>
                  <div className="service-command">
                    <code>{startCommand(active)}</code>
                    <button
                      className="link-button"
                      onClick={() => copy(startCommand(active), `start:${active.name}`)}
                    >
                      {copied === `start:${active.name}` ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  {stopCommand(active) && (
                    <>
                      <p className="service-command-label">stop</p>
                      <div className="service-command">
                        <code>{stopCommand(active)}</code>
                        <button
                          className="link-button"
                          onClick={() => copy(stopCommand(active), `stop:${active.name}`)}
                        >
                          {copied === `stop:${active.name}` ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                    </>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
