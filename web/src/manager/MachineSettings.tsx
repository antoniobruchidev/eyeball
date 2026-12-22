import { useState } from 'react'
import * as api from './api'
import { Dialog } from './Dialog'
import { EXACT } from './fields'
import { asNetwork, sameNetwork, typed } from './network'
import { Field, NetworkFields, Switch } from './NetworkFields'
import { RestartManager } from './RestartManager'
import type { MachineChanges, MachineSettings as Settings, RepoList } from './types'
import { useAction } from './useAction'
import { useLoaded } from './useLoaded'
import { VoiceNotes } from './VoiceNotes'

interface Props {
  /** The current list: what needs a restart once the settings are saved. */
  list: RepoList | null
  onChanged: () => Promise<unknown>
  /** The manager was told to restart. */
  onRestarting: () => void
  onClose: () => void
  /** Passed in so a test can pin the address. */
  page?: api.Page
}

export function MachineSettings(props: Props) {
  const { value, waiting } = useLoaded(api.fetchSettings)
  if (value === null) return <Dialog title="Settings" onClose={props.onClose}>{waiting}</Dialog>
  return <SettingsForm {...props} loaded={value} />
}

const asTyped = (settings: Settings) => ({
  network: typed(settings.network),
  terminal: settings.terminal,
  voice: settings.voice,
  path: settings.service_path ?? '',
})

function SettingsForm({ list, onChanged, onRestarting, onClose, loaded, page = window.location }: Props & {
  loaded: Settings
}) {
  const [saved, setSaved] = useState(loaded)
  const [form, setForm] = useState(() => asTyped(loaded))
  const [done, setDone] = useState(false)
  const { act, doing, sending, pending, shown } = useAction(onChanged)
  const set = (part: Partial<typeof form>) => { setDone(false); setForm({ ...form, ...part }) }

  // Only what was changed here: somebody else may have changed the rest.
  const network = asNetwork(form.network)
  const changes: MachineChanges = {
    ...(!sameNetwork(network, saved.network) && { network }),
    ...(form.terminal !== saved.terminal && { terminal: form.terminal }),
    ...(form.voice !== saved.voice && { voice: form.voice }),
    ...(form.path.trim() !== (saved.service_path ?? '') && { service_path: form.path.trim() }),
  }
  const changed = Object.keys(changes).length > 0

  function save() {
    if (!changed) return
    act({
      doing: 'Saving…',
      call: () => api.saveSettings(changes),
      onDone: now => { setSaved(now); setForm(asTyped(now)); setDone(true) },
    })
  }

  return (
    <Dialog title="Settings" busy={sending} unsaved={changed} onClose={onClose}>
      <form className="settings" onSubmit={event => { event.preventDefault(); save() }}>
        <p className="settings-intro">For this page and for every repo without a setting of its own.</p>
        <fieldset disabled={pending}>
          <NetworkFields value={form.network} saved={saved.network} password={saved.terminal_password}
            what="this page and your repos" onChange={next => set({ network: next })} />
          <Switch label="Terminal" checked={form.terminal} onChange={terminal => set({ terminal })}
            hint="Each repo's dashboard gets a terminal, which can run any command on this machine. Other devices need the terminal password for it." />
          <Switch label="Voice" checked={form.voice} onChange={voice => set({ voice })}
            hint="Speak to the terminal instead of typing." />
          <VoiceNotes service={saved.voice_service} voice={form.voice} terminal={form.terminal} />
          <details>
            <summary>Advanced</summary>
            <Field label="PATH" hint="Where your repos look for programs such as node, docker and claude.">
              {props => (
                <textarea {...props} {...EXACT} rows={3} value={form.path}
                  onChange={event => set({ path: event.target.value })} />
              )}
            </Field>
          </details>
        </fieldset>
        {changes.network && !api.isLoopback(page.hostname) && (
          <p className="settings-note" role="status">
            After the restart, this page may no longer be reachable from this device.
          </p>
        )}
        {shown}
        <button type="submit" className="button" disabled={pending || !changed}>{doing ?? 'Save'}</button>
      </form>
      {done && !pending && <Saved list={list} onChanged={onChanged} onRestarting={onRestarting} />}
    </Dialog>
  )
}

function Saved({ list, onChanged, onRestarting }: Pick<Props, 'list' | 'onChanged' | 'onRestarting'>) {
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
