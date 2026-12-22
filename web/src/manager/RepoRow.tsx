import { useEffect, useRef, useState } from 'react'
import { useSettled } from '../lib/useSettled'
import * as api from './api'
import { RepoSettings } from './RepoSettings'
import { SetUpActions } from './SetUpActions'
import type { Repo, RepoState } from './types'
import { useAction } from './useAction'
import { useCopy } from './useCopy'

interface Props {
  repo: Repo
  bootSupported: boolean
  /** Fetch the list again; settles once it is shown. */
  onChanged: () => Promise<unknown>
  /** Passed in so a test can pin the address. */
  page?: api.Page
}

const STATES: Record<RepoState, { text: string; dot: string }> = {
  running: { text: 'running', dot: 'up' },
  running_elsewhere: { text: 'running in a terminal', dot: 'up' },
  starting: { text: 'starting', dot: 'starting' },
  stopped: { text: 'stopped', dot: 'down' },
  // Not just "failed", which on the same row counts tasks.
  failed: { text: 'server failed', dot: 'exited' },
  not_set_up: { text: 'not set up', dot: 'down' },
  missing: { text: 'folder missing', dot: 'exited' },
}

const ENDING = {
  stop: { verb: 'Stop', doing: 'stopping…', send: api.stopRepo },
  restart: { verb: 'Restart', doing: 'restarting…', send: api.restartRepo },
  remove: { verb: 'Remove', doing: 'removing…', send: api.removeRepo },
} satisfies Record<string, {
  verb: string; doing: string; send: (slug: string, confirm: boolean) => Promise<unknown>
}>
type Ending = keyof typeof ENDING

/** `sessions` as the server counted them; undefined before it was asked. */
interface Question { ending: Ending; sessions?: number | null }

function sessionsWarning(sessions: number | null): string {
  const end = 'will end, including any Claude session'
  if (sessions === null) return `Open terminal sessions could not be counted. Any that are open ${end}.`
  return `${sessions} open terminal ${sessions === 1 ? 'session' : 'sessions'} ${end}.`
}

function questionText({ ending, sessions }: Question, repo: Repo): string {
  if (sessions !== undefined) return sessionsWarning(sessions)
  if (ending === 'remove') {
    const first = repo.state === 'missing' ? '' : ' If it runs, it is stopped first.'
    return `Remove ${repo.name} from this list?${first} The folder and its Eyeball history stay.`
  }
  return `${repo.name} was started in a terminal, not from this page. Stop it there, too?`
}

function restartLabel(repo: Repo): string | null {
  if (repo.state !== 'running') return null
  const reasons = [repo.outdated && 'update', repo.restart_needed && 'apply'].filter(Boolean)
  return reasons.length ? `Restart to ${reasons.join(' and ')}` : null
}

export function RepoRow({ repo, bootSupported, onChanged, page = window.location }: Props) {
  const { slug, name, state } = repo
  const { act, doing, pending, clearError, shown } = useAction(onChanged)
  const [question, setQuestion] = useState<Question | null>(null)
  const [setUpDid, setSetUpDid] = useState<string[] | null>(null)
  const [command, setCommand] = useState<string | null>(null)
  const [inSettings, setInSettings] = useState(false)

  // Asked about a repo that is no longer like that.
  useEffect(() => { setQuestion(null) }, [state])

  function ask(next: Question) {
    clearError()
    setQuestion(next)
  }

  function end(ending: Ending, confirm: boolean) {
    setQuestion(null)
    const { doing, send } = ENDING[ending]
    act<unknown>({
      doing,
      call: () => send(slug, confirm),
      onError: e => {
        if (!(e instanceof api.SessionsError)) return false
        setQuestion({ ending, sessions: e.sessions })
        return true
      },
    })
  }

  function start() {
    setQuestion(null)
    act({ doing: 'starting…', call: () => api.startRepo(slug) })
  }

  function setUp() {
    setQuestion(null)
    setSetUpDid(null)
    act({ doing: 'setting up…', call: () => api.setUpRepo(slug), onDone: r => setSetUpDid(r.actions) })
  }

  function setBoot(on: boolean) {
    setQuestion(null)
    setCommand(null)
    act({ doing: 'saving…', call: () => api.setBoot(slug, on), onDone: r => setCommand(r.command) })
  }

  const elsewhere = state === 'running_elsewhere'
  const running = state === 'running' || elsewhere
  const usable = state !== 'missing' && state !== 'not_set_up'
  const url = running ? api.openUrl(repo, page) : null
  const restart = restartLabel(repo)

  return (
    <li className="repo" aria-label={name}>
      <div className="repo-id">
        <span className="repo-name">{name}</span>
        {repo.custom_address && <span className="repo-tag">custom address</span>}
        <span className="repo-path">{repo.path}</span>
      </div>
      <div className="repo-state">
        <span className={`dot dot--${doing ? 'starting' : STATES[state].dot}`} aria-hidden="true" />
        <span aria-live="polite">{doing ?? STATES[state].text}</span>
      </div>
      <div className="repo-counts">
        {usable && (repo.to_check === null
          ? <span title="The tasks of this repo could not be read">–</span>
          : <span>{repo.to_check} to check</span>)}
        {usable && !!repo.failed && <span className="repo-failed">{repo.failed} failed</span>}
      </div>
      <div className="repo-actions">
        {url !== null && (
          <a className="button" href={url} target="_blank" rel="noopener" aria-label={`Open ${name}`}>Open</a>
        )}
        {running && url === null && !repo.remote && <span className="repo-note">this machine only</span>}
        {state === 'not_set_up' && (
          <button type="button" className="button" disabled={pending} aria-label={`Set up ${name}`} onClick={setUp}>
            Set up
          </button>
        )}
        {(state === 'stopped' || state === 'failed') && (
          <button type="button" className="button" disabled={pending} aria-label={`Start ${name}`} onClick={start}>
            Start
          </button>
        )}
        {restart && (
          <button type="button" className="button" disabled={pending} aria-label={`${restart}: ${name}`}
            onClick={() => end('restart', false)}>
            {restart}
          </button>
        )}
        {/* Also for a failed one: systemd goes on trying until it is stopped. */}
        {(running || state === 'starting' || state === 'failed') && (
          <button type="button" className="button" disabled={pending} aria-label={`Stop ${name}`}
            onClick={() => elsewhere ? ask({ ending: 'stop' }) : end('stop', false)}>
            Stop
          </button>
        )}
      </div>
      <div className="repo-boot">
        {usable && (
          <label>
            <input type="checkbox" checked={repo.at_boot} disabled={pending || !bootSupported}
              aria-label={`${name} at boot`} onChange={() => setBoot(!repo.at_boot)} />
            <span>at boot</span>
          </label>
        )}
        {usable && !bootSupported && <span className="repo-note">not available on this system</span>}
      </div>
      <div className="repo-manage">
        {state !== 'missing' && (
          <button type="button" className="link-button" aria-label={`Settings ${name}`}
            onClick={() => setInSettings(true)}>
            Settings
          </button>
        )}
        <button type="button" className="link-button" disabled={pending} aria-label={`Remove ${name}`}
          onClick={() => ask({ ending: 'remove' })}>
          Remove
        </button>
      </div>
      {inSettings && (
        <RepoSettings repo={repo} page={page} onChanged={onChanged} onClose={() => setInSettings(false)} />
      )}

      <div className="repo-more">
        {question && (
          <Confirm
            // A new question is a new one to read, so focus moves to it.
            key={`${question.ending}-${question.sessions}`}
            verb={ENDING[question.ending].verb} name={name}
            text={questionText(question, repo)}
            anyway={question.sessions !== undefined}
            onYes={() => end(question.ending, question.sessions !== undefined)}
            onNo={() => setQuestion(null)}
          />
        )}
        {shown}
        {state === 'failed' && repo.log.length > 0 && (
          <pre className="service-log" tabIndex={0} role="group" aria-label={`Last log lines of ${name}`}>
            {repo.log.join('\n')}
          </pre>
        )}
        {/* Always there: a region that arrives with its text is not read out. */}
        <div className="repo-result" aria-live="polite">
          {command !== null && <BootCommand command={command} onClose={() => setCommand(null)} />}
          {setUpDid && (
            <div className="repo-panel">
              <SetUpActions actions={setUpDid} />
              <button type="button" className="button" onClick={() => setSetUpDid(null)}>Close</button>
            </div>
          )}
        </div>
      </div>
    </li>
  )
}

/** The focus goes to the question, never to its answer. */
function Confirm({ verb, name, text, anyway, onYes, onNo }: {
  verb: string
  name: string
  text: string
  anyway: boolean
  onYes: () => void
  onNo: () => void
}) {
  const panel = useRef<HTMLDivElement>(null)
  const settled = useSettled()
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [])
  return (
    <div className="repo-panel" role="group" aria-label={`${verb} ${name}?`} tabIndex={-1} ref={panel}>
      <p>{text}</p>
      <div className="repo-panel-row">
        <button type="button" className="button button--fail"
          onClick={() => { if (settled()) onYes() }}
          // Enter held down is a click for every repeat.
          onKeyDown={event => { if (event.repeat) event.preventDefault() }}
          aria-label={`${verb} ${name}${anyway ? ' anyway' : ''}`}>
          {verb}{anyway && ' anyway'}
        </button>
        <button type="button" className="button" onClick={onNo}>Cancel</button>
      </div>
    </div>
  )
}

function BootCommand({ command, onClose }: { command: string; onClose: () => void }) {
  const { copy, label, refused } = useCopy(command, 'command')

  return (
    <div className="repo-panel">
      <p>
        It starts when you log in to the machine. To have it start at boot, before anybody
        logs in, run this once in a terminal on the machine:
      </p>
      <code className="repo-command">{command}</code>
      <div className="repo-panel-row">
        <button type="button" className="button" onClick={copy}>{label}</button>
        <button type="button" className="button" onClick={onClose}>Close</button>
      </div>
      {refused && <p>{refused}</p>}
    </div>
  )
}
