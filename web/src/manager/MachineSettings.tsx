import { useState } from 'react'
import * as api from './api'
import { Dialog } from './Dialog'
import { EXACT } from './fields'
import { asNetwork, lacksAddress, sameNetwork, typed } from './network'
import { Field, NetworkFields, Switch } from './NetworkFields'
import { RestartManager } from './RestartManager'
import type { MachineChanges, MachineSettings as Settings, RepoList } from './types'
import { useAction } from './useAction'
import { useLoaded } from './useLoaded'
import { useSaved } from './useSaved'
import { VoiceNotes } from './VoiceNotes'

interface Props {
  /** The current list: what needs a restart once the settings are saved. */
  list: RepoList | null
  onChanged: () => Promise<unknown>
  /** The manager was told to restart. */
  onRestarting: () => void
  /** Opens the screen for services set up by hand; absent if there are none. */
  onServices?: () => void
  onClose: () => void
  /** Passed in so a test can pin the address. */
  page?: api.Page
}

export function MachineSettings(props: Props) {
  const { value, waiting } = useLoaded(api.fetchSettings)
  if (value === null) {
    return (
      <Dialog title="Settings" onClose={props.onClose}>
        {waiting}
        <Services onOpen={props.onServices} />
      </Dialog>
    )
  }
  return <SettingsForm {...props} loaded={value} />
}

function Services({ onOpen, disabled }: { onOpen?: () => void; disabled?: boolean }) {
  if (!onOpen) return null
  return (
    <p className="settings-services">
      <button type="button" className="link-button" disabled={disabled} onClick={onOpen}>
        Review existing services
      </button>
    </p>
  )
}

/** What the switch does not close. */
function StillOpen({ repos }: { repos: string[] }) {
  if (repos.length === 0) return null
  const one = repos.length === 1
  return (
    <div className="settings-note">
      <p>
        Other devices still reach {one ? 'this repo, which has an address of its own' : 'these repos, which have an address of their own'}:{' '}
        <strong>{repos.join(', ')}</strong>.
      </p>
      <p>
        To close {one ? 'it' : 'them'} too, open Settings in {one ? 'its row' : 'the row of each'}, tick "Use this
        machine's address", save, and restart it if it is running.
      </p>
    </div>
  )
}

const asTyped = (settings: Settings) => ({
  network: typed(settings.network),
  terminal: settings.terminal,
  voice: settings.voice,
  path: settings.service_path ?? '',
})

function SettingsForm({ list, onChanged, onRestarting, onServices, onClose, loaded, page = window.location }: Props & {
  loaded: Settings
}) {
  const [saved, setSaved] = useState(loaded)
  const [form, setForm] = useState(() => asTyped(loaded))
  const { done, stale, mark, clear } = useSaved(list)
  const { act, doing, sending, pending, shown } = useAction(onChanged)
  const set = (part: Partial<typeof form>) => { clear(); setForm({ ...form, ...part }) }

  // Only what was changed here: somebody else may have changed the rest.
  const network = asNetwork(form.network)
  const changes: MachineChanges = {
    ...(!sameNetwork(network, saved.network) && { network }),
    ...(form.terminal !== saved.terminal && { terminal: form.terminal }),
    ...(form.voice !== saved.voice && { voice: form.voice }),
    ...(form.path.trim() !== (saved.service_path ?? '') && { service_path: form.path.trim() }),
  }
  const changed = Object.keys(changes).length > 0
  const incomplete = lacksAddress(form.network)

  function save() {
    if (!changed || incomplete) return
    act({
      doing: 'Saving…',
      call: () => api.saveSettings(changes),
      onDone: now => { setSaved(now); setForm(asTyped(now)); mark() },
    })
  }

  return (
    <Dialog title="Settings" busy={sending} unsaved={changed} onClose={onClose}>
      <form className="settings" onSubmit={event => { event.preventDefault(); save() }}>
        <p className="settings-intro">For this page and for every repo without a setting of its own.</p>
        <fieldset disabled={pending}>
          <NetworkFields value={form.network} saved={saved.network} password={saved.terminal_password}
            tailscale={list ? list.machine.tailscale : saved.tailscale}
            what={saved.open_by_themselves.length > 0
              ? 'this page and the repos without an address of their own' : 'this page and your repos'}
            onChange={next => set({ network: next })} />
          {!form.network.open && <StillOpen repos={saved.open_by_themselves} />}
          <Switch label="Terminal" checked={form.terminal} onChange={terminal => set({ terminal })}
            hint="Each repo's dashboard gets a terminal, which can run any command on this machine. Other devices need the terminal password for it." />
          <Switch label="Voice" checked={form.voice} onChange={voice => set({ voice })}
            hint="Speak to the terminal instead of typing." />
          <VoiceNotes service={saved.voice_service} voice={form.voice} terminal={form.terminal} />
          <details>
            <summary>Advanced</summary>
            {saved.service_path_problem !== null ? (
              <p className="settings-note">
                The PATH your repos start with cannot be read, so it cannot be changed here: {saved.service_path_problem}
              </p>
            ) : (
              <Field label="PATH" hint={<>
                Where your repos look for programs such as node, docker and claude.
                {saved.service_path === null && ' None is saved: type one only if a repo does not find its programs.'}
              </>}>
                {props => (
                  <textarea {...props} {...EXACT} rows={3} value={form.path}
                    onChange={event => set({ path: event.target.value })} />
                )}
              </Field>
            )}
          </details>
        </fieldset>
        {changes.network && !api.isLoopback(page.hostname) && (
          <p className="settings-note" role="status">
            After the restart, this page may no longer be reachable from this device.
          </p>
        )}
        <button type="submit" className="button" disabled={pending || !changed || incomplete}>{doing ?? 'Save'}</button>
      </form>
      {/* Outside the form: the password prompt is one itself. */}
      {shown}
      {done && !pending && <Saved stale={stale} list={list} onChanged={onChanged} onRestarting={onRestarting} />}
      {/* It takes the place of this dialog, and of what is typed here. */}
      <Services onOpen={onServices} disabled={changed || pending} />
    </Dialog>
  )
}

function Saved({ stale, list, onChanged, onRestarting }: Pick<Props, 'list' | 'onChanged' | 'onRestarting'> & {
  stale: boolean
}) {
  if (stale) {
    return (
      <p className="settings-saved" role="status">
        Saved. Which servers need a restart could not be checked. This page keeps trying.
      </p>
    )
  }
  const manager = list?.machine.restart_needed
  const repos = list?.repos.filter(repo => repo.restart_needed) ?? []
  if (!manager && repos.length === 0) {
    return <p className="settings-saved" role="status">Saved. Repos that are stopped use this when they start.</p>
  }
  return (
    <div className="settings-saved">
      <p role="status">Saved. Restart to apply:</p>
      <ul>
        {manager && <li>The manager. <RestartManager onChanged={onChanged} onSent={onRestarting} /></li>}
        {repos.length > 0 && (
          <li>{repos.map(repo => repo.name).join(', ')}, with the button in {repos.length === 1 ? 'its row' : 'their rows'}.</li>
        )}
      </ul>
    </div>
  )
}
