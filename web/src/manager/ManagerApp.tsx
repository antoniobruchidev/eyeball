import { useCallback, useEffect, useState } from 'react'
import { Attribution } from '../components/Attribution'
import { installHiddenLock } from '../lib/terminalLock'
import { AddRepo } from './AddRepo'
import { AccessError, NoAnswerError, restartManager } from './api'
import { RepoRow } from './RepoRow'
import { useAction } from './useAction'
import { useRepos } from './useRepos'
import '../styles.css'

/** How long a restart may take before the page stops expecting it. */
const RESTART_MS = 30_000

function Problem({ problem }: { problem: unknown }) {
  const message = problem instanceof Error ? problem.message : String(problem)
  return (
    <p className="manager-problem" role="status">
      {problem instanceof NoAnswerError
        ? <>not connected. {message} Trying again.</>
        : <>The list could not be refreshed. {message}</>}
      {problem instanceof AccessError && (
        <button type="button" className="button" onClick={() => window.location.reload()}>Reload</button>
      )}
    </p>
  )
}

export function ManagerApp() {
  const { list, problem, refresh } = useRepos()
  const [adding, setAdding] = useState(false)
  // Which manager was told to restart and when, until another one answers.
  const [restarting, setRestarting] = useState<{ instance: string; at: number } | null>(null)
  const [lost, setLost] = useState(false)
  const { act, doing, pending, shown } = useAction(refresh)
  const closeAdding = useCallback(() => setAdding(false), [])
  const machine = list?.machine

  // As the dashboard: locked again after being hidden a while.
  useEffect(() => installHiddenLock(), [])

  const title = machine ? `Eyeball on ${machine.name}` : 'Eyeball'
  useEffect(() => { document.title = title }, [title])

  // Every answer is a new `list`. Until it goes down the old manager answers,
  // and one that still does after a while is not going to.
  useEffect(() => {
    if (restarting === null || !list) return
    if (list.machine.instance !== restarting.instance || Date.now() - restarting.at > RESTART_MS) {
      setRestarting(null)
      return
    }
    setLost(false)
    const timer = setTimeout(() => setLost(true), RESTART_MS)
    return () => clearTimeout(timer)
  }, [list, restarting])

  return (
    <div className="manager">
      <header className="header">
        <h1>{title}</h1>
        <button type="button" className="button" onClick={() => setAdding(true)}>Add repo</button>
        <Attribution />
      </header>
      <main>
        {machine?.network_error && <p className="manager-warning" role="alert">{machine.network_error}</p>}
        {restarting !== null && !lost && (
          <p className="manager-warning" role="status">
            Restarting the manager. This page goes on by itself once it answers. If you changed its
            address, open it at the new one.
          </p>
        )}
        {restarting !== null && lost && (
          <p className="manager-warning" role="status">
            not connected. The manager did not come back after the restart. Its address may have
            changed: if so, open this page at the new one. Otherwise, run <code>eyeball manager</code> in
            a terminal on the machine to see why. This page keeps trying.
          </p>
        )}
        {restarting === null && machine?.restart_needed && (
          <div className="manager-warning">
            <p>The manager itself needs a restart to use its new settings. Your repos keep running.</p>
            <button type="button" className="button" disabled={pending} onClick={() => act({
              doing: 'restarting…', call: restartManager,
              onDone: () => setRestarting({ instance: machine.instance, at: Date.now() }),
            })}>
              {doing ?? 'Restart the manager'}
            </button>
            {shown}
          </div>
        )}
        {problem !== null && !(restarting !== null && problem instanceof NoAnswerError) && <Problem problem={problem} />}

        {!list && problem === null && <p className="manager-empty">Loading…</p>}
        {list?.repos.length === 0 && (
          <div className="manager-empty">
            <p><strong>No repos yet</strong></p>
            <p>Add a folder of this machine to set it up, run it and open it from here.</p>
          </div>
        )}
        {list && list.repos.length > 0 && (
          <ul className="repos">
            {list.repos.map(repo => (
              <RepoRow key={repo.slug} repo={repo} bootSupported={list.machine.boot_supported} onChanged={refresh} />
            ))}
          </ul>
        )}
      </main>
      {adding && <AddRepo repos={list?.repos ?? []} onChanged={refresh} onClose={closeAdding} />}
    </div>
  )
}
