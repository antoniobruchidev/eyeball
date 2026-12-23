import { useEffect, useState } from 'react'
import * as api from './api'
import { Command } from './Command'
import { Confirm } from './Confirm'
import { PortsChanged } from './PortsChanged'
import { RepoSettings } from './RepoSettings'
import { sessionsWarning } from './sessions'
import { SetUpActions } from './SetUpActions'
import type { Repo, RepoState, SetUp } from './types'
import { useAction } from './useAction'

interface Props {
  repo: Repo
  /** This computer's Tailscale address now, for the settings. */
  tailscale?: string | null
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

export function RepoRow({ repo, bootSupported, tailscale, onChanged, page = window.location }: Props) {
  const { slug, name, state } = repo
  const { act, doing, pending, clearError, shown } = useAction(onChanged)
  const [question, setQuestion] = useState<Question | null>(null)
  const [setUpDid, setSetUpDid] = useState<SetUp | null>(null)
  const [command, setCommand] = useState<string | null>(null)
  const [askingHooks, setAskingHooks] = useState(false)
  const [hooksDid, setHooksDid] = useState<string[] | null>(null)
  const [inSettings, setInSettings] = useState(false)

  function dropQuestions() {
    setQuestion(null)
    setAskingHooks(false)
  }

  // Asked about a repo that is no longer like that.
  useEffect(dropQuestions, [state])

  function ask(next: Question) {
    clearError()
    dropQuestions()
    setQuestion(next)
  }

  function end(ending: Ending, confirm: boolean) {
    dropQuestions()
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
    dropQuestions()
    act({ doing: 'starting…', call: () => api.startRepo(slug) })
  }

  function setUp() {
    dropQuestions()
    setSetUpDid(null)
    act({ doing: 'setting up…', call: () => api.setUpRepo(slug), onDone: setSetUpDid })
  }

  function askAboutHooks() {
    clearError()
    dropQuestions()
    setHooksDid(null)
    setAskingHooks(true)
  }

  function updateHooks() {
    setAskingHooks(false)
    act({ doing: 'updating…', call: () => api.updateHooks(slug), onDone: r => setHooksDid(r.actions) })
  }

  function setBoot(on: boolean) {
    dropQuestions()
    setCommand(null)
    act({ doing: 'saving…', call: () => api.setBoot(slug, on), onDone: r => setCommand(r.command) })
  }

  const elsewhere = state === 'running_elsewhere'
  const running = state === 'running' || elsewhere
  const verb = question && ENDING[question.ending].verb
  const anyway = question?.sessions === undefined ? '' : ' anyway'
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
        {usable && repo.hooks === 'old' && (
          <button type="button" className="button" disabled={pending}
            aria-label={`Update ${name} for the phone chat`} onClick={askAboutHooks}>
            Update for the phone chat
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
        <RepoSettings repo={repo} tailscale={tailscale} page={page} onChanged={onChanged} onClose={() => setInSettings(false)} />
      )}

      <div className="repo-more">
        {question && (
          <Confirm
            // A new question is a new one to read, so focus moves to it.
            key={`${question.ending}-${question.sessions}`}
            title={`${verb} ${name}?`}
            yes={`${verb}${anyway}`} yesLabel={`${verb} ${name}${anyway}`}
            onYes={() => end(question.ending, question.sessions !== undefined)}
            onNo={() => setQuestion(null)}
          >
            <p>{questionText(question, repo)}</p>
          </Confirm>
        )}
        {askingHooks && (
          <Confirm title={`Update ${name}?`} harmless yes="Update" yesLabel={`Update ${name} for the phone chat`}
            onYes={updateHooks} onNo={() => setAskingHooks(false)}>
            <p>
              The file .claude/settings.json in {repo.path} changes: Eyeball's hooks are added to it,
              so that Claude can report to the phone. That file is often in git, so the change will
              show up there.
            </p>
          </Confirm>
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
          {hooksDid && (
            <div className="repo-panel">
              <p>
                Updated. Start Claude again in each terminal of {name} where it is open: one that is
                already running does not use the change.
              </p>
              <SetUpActions actions={hooksDid} label="What the update did" />
              <button type="button" className="button" onClick={() => setHooksDid(null)}>Close</button>
            </div>
          )}
          {setUpDid && (
            <div className="repo-panel">
              <PortsChanged change={setUpDid.ports_changed} />
              <SetUpActions actions={setUpDid.actions} />
              <button type="button" className="button" onClick={() => setSetUpDid(null)}>Close</button>
            </div>
          )}
        </div>
      </div>
    </li>
  )
}

function BootCommand({ command, onClose }: { command: string; onClose: () => void }) {
  return (
    <div className="repo-panel">
      <p>
        It starts when you log in to the machine. To have it start at boot, before anybody
        logs in, run this once in a terminal on the machine:
      </p>
      <Command command={command}>
        <button type="button" className="button" onClick={onClose}>Close</button>
      </Command>
    </div>
  )
}
