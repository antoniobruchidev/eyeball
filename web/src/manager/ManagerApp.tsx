import { useCallback, useEffect, useRef, useState } from 'react'
import { Attribution } from '../components/Attribution'
import { DevicePrompts } from '../components/DevicePrompts'
import { errorCopy } from '../components/UnlockPrompt'
import { waiting } from '../lib/devices'
import { lock, lockHidden, onceHidden } from '../lib/terminalLock'
import { onWake } from '../lib/wake'
import { LockNow } from '../components/LockTimes'
import { DevicesDialog, LinkDialog, PhoneDialog } from './AccessDialogs'
import { AdoptionDialog, AdoptionNotice } from './Adoption'
import { AddRepo } from './AddRepo'
import { AccessError } from '../lib/access'
import { fetchDevices, fetchRepos, NoAnswerError, NoDevicesError } from './api'
import { MachineSettings } from './MachineSettings'
import { RepoRow } from './RepoRow'
import { RestartManager } from './RestartManager'
import { useAdoption } from './useAdoption'
import { usePolled } from './usePolled'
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

type Opened = 'devices' | 'settings' | 'phone' | 'link' | 'add' | 'services'

export function ManagerApp() {
  const { value: list, problem, refresh } = usePolled(fetchRepos)
  // The manager has no stream of changes to follow, so these are polled too.
  // The list says whether there are any devices. If it cannot be had, they are
  // asked for anyway: one may be waiting to be let in.
  const { value: devices, problem: devicesFailure, refresh: refreshDevices }
    = usePolled(fetchDevices, list ? list.machine.remote : problem !== null)
  const alone = list ? !list.machine.remote : devicesFailure instanceof NoDevicesError
  const devicesProblem = alone ? null : devicesFailure
  const [opened, setOpened] = useState<Opened | null>(null)
  // Which manager was told to restart and when, until another one answers.
  const [restarting, setRestarting] = useState<{ instance: string; at: number } | null>(null)
  const [lost, setLost] = useState(false)
  const close = useCallback(() => setOpened(null), [])
  const adoption = useAdoption(opened === 'services', refresh)
  const reviewServices = () => setOpened('services')
  const heading = useRef<HTMLHeadingElement>(null)
  const machine = list?.machine
  const pending = devices === null ? [] : waiting(devices.devices)
  // The manager waits for an address that is not there.
  const tailscaleOff = machine?.network_host === 'tailscale' && machine.tailscale === null

  // As the dashboard: locked again after being hidden a while. What holds a
  // token goes, too; anything else may hold something typed.
  // After a sleep of the computer always, however long the unlock holds.
  useEffect(() => {
    const closeLinks = () => setOpened(now => now === 'link' || now === 'phone' ? null : now)
    const offHidden = onceHidden(() => { lockHidden(); closeLinks() })
    const offWake = onWake(() => { lock(); closeLinks() })
    return () => { offHidden(); offWake() }
  }, [])

  // What opened a dialog may be gone by the time it closes.
  const wasOpen = useRef(false)
  useEffect(() => {
    if (wasOpen.current && opened === null && document.activeElement === document.body) heading.current?.focus()
    wasOpen.current = opened !== null
  }, [opened])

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

  function restartSent() {
    if (machine) setRestarting({ instance: machine.instance, at: Date.now() })
    setOpened(null)
  }

  // Any answer, a refusal too, is a sign of life and says more than these.
  const silent = problem === null || problem instanceof NoAnswerError
  // Then the devices cannot be asked for either, and the list says why.
  const unheard = problem instanceof NoAnswerError || problem instanceof AccessError
  const restartButton = <RestartManager onChanged={refresh} onSent={restartSent} />
  const about = {
    alone, networkError: machine?.network_error ?? null,
    onSettings: () => setOpened('settings'), onClose: close,
  }

  return (
    <div className="manager">
      <header className="header">
        <h1 ref={heading} tabIndex={-1}>{title}</h1>
        <nav className="manager-nav" aria-label="This machine">
          <button type="button" className="button" onClick={() => setOpened('devices')}>Devices</button>
          <button type="button" className="button" onClick={() => setOpened('settings')}>Settings</button>
          <button type="button" className="button" onClick={() => setOpened('phone')}>Connect phone</button>
          <button type="button" className="button" onClick={() => setOpened('link')}>Open on another computer</button>
          <button type="button" className="button" onClick={() => setOpened('add')}>Add repo</button>
          <LockNow className="button" />
        </nav>
        <Attribution />
      </header>
      <main>
        <DevicePrompts guardClicks devices={pending} onAnswered={() => void refreshDevices()} />
        {machine?.network_error && (
          <div className="manager-warning">
            <p role="alert">{machine.network_error}</p>
            <div className="repo-panel-row">
              <button type="button" className="button" onClick={() => setOpened('settings')}>Open Settings</button>
              {/* What was wrong may be put right without a new setting. */}
              {restarting === null && !machine.restart_needed && restartButton}
            </div>
          </div>
        )}
        {tailscaleOff && (
          <p className="manager-warning" role="status">
            Tailscale is not connected, so other devices cannot reach this computer yet.
          </p>
        )}
        {restarting !== null && silent && !lost && (
          <p className="manager-warning" role="status">
            Restarting the manager. This page goes on by itself once it answers. If you changed its
            address, open it at the new one.
          </p>
        )}
        {restarting !== null && silent && lost && (
          <p className="manager-warning" role="status">
            not connected. The manager did not come back after the restart. Its address may have
            changed: if so, open this page at the new one. Otherwise, run <code>eyeball manager</code> in
            a terminal on the machine to see why. This page keeps trying.
          </p>
        )}
        {restarting === null && machine?.restart_needed && (
          <div className="manager-warning">
            <p>The manager itself needs a restart to use its new settings. Your repos keep running.</p>
            {restartButton}
          </div>
        )}
        {problem !== null && !(restarting !== null && silent) && <Problem problem={problem} />}

        {devicesProblem !== null && !unheard && restarting === null && (
          <p className="manager-problem" role="status">
            New devices that ask to be let in cannot be shown for now. {errorCopy(devicesProblem)} Trying again.
          </p>
        )}

        <AdoptionNotice adoption={adoption} reviewing={opened === 'services'} onReview={reviewServices}
          onDismissed={() => heading.current?.focus()}
          restart={restarting === null && !machine?.restart_needed && restartButton} />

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
              <RepoRow key={repo.slug} repo={repo} bootSupported={list.machine.boot_supported}
                tailscale={list.machine.tailscale} onChanged={refresh} />
            ))}
          </ul>
        )}
      </main>
      {opened === 'devices' && (
        <DevicesDialog {...about} devices={devices} problem={devicesProblem} onChanged={refreshDevices} onConnectPhone={() => setOpened('phone')} />
      )}
      {opened === 'settings' && (
        <MachineSettings list={list} onChanged={refresh} onRestarting={restartSent}
          onServices={adoption.nothing ? undefined : reviewServices} onClose={close} />
      )}
      {opened === 'services' && <AdoptionDialog adoption={adoption} onClose={close} />}
      {opened === 'phone' && <PhoneDialog {...about} tailscaleOff={tailscaleOff} />}
      {opened === 'link' && <LinkDialog {...about} />}
      {opened === 'add' && <AddRepo repos={list?.repos ?? []} onChanged={refresh} onClose={close} />}
    </div>
  )
}
