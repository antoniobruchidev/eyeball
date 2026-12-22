import { useRef, useState } from 'react'
import * as api from './api'
import { Dialog } from './Dialog'
import { EXACT } from './fields'
import { asNetwork, isOpen, lacksAddress, sameNetwork, typed } from './network'
import { Field, NetworkFields, Switch } from './NetworkFields'
import type { MachineSettings, Repo, RepoChanges, RepoSettings as Settings } from './types'
import { useAction } from './useAction'
import { useLoaded } from './useLoaded'
import { useSaved } from './useSaved'
import { VoiceNotes } from './VoiceNotes'

interface Props {
  repo: Repo
  /** As the list has it now; without it, as when the dialog was opened. */
  tailscale?: string | null
  onChanged: () => Promise<unknown>
  onClose: () => void
  page?: api.Page
}

export function RepoSettings(props: Props) {
  const { slug, name } = props.repo
  const { value, waiting } = useLoaded(() => Promise.all([api.fetchSettings(), api.fetchRepoSettings(slug)]))
  if (value === null) return <Dialog title={`Settings of ${name}`} onClose={props.onClose}>{waiting}</Dialog>
  return <RepoForm {...props} machine={value[0]} loaded={value[1]} />
}

const NO_VARIABLE = { name: '', value: '' }

const asTyped = (settings: Settings, machine: MachineSettings) => ({
  tester: settings.tester,
  probe: settings.probe,
  terminal: settings.terminal,
  voice: settings.voice,
  own: settings.network !== null,
  network: typed(settings.network ?? machine.network),
  removed: [] as string[],
  variable: NO_VARIABLE,
})

function RepoForm({ repo, tailscale, onChanged, onClose, machine, loaded, page = window.location }: Props & {
  machine: MachineSettings
  loaded: Settings
}) {
  const { name } = repo
  const [saved, setSaved] = useState(loaded)
  const [form, setForm] = useState(() => asTyped(loaded, machine))
  const { done, stale, mark, clear } = useSaved(repo)
  const [mistake, setMistake] = useState<string | null>(null)
  const { act, doing, sending, pending, clearError, shown } = useAction(onChanged)
  const valueField = useRef<HTMLInputElement>(null)

  function set(part: Partial<typeof form>) {
    clear()
    setMistake(null)
    setForm({ ...form, ...part })
  }

  const network = form.own ? asNetwork(form.network) : null
  const sameAddress = network === null || saved.network === null
    ? network === saved.network : sameNetwork(network, saved.network)
  const variable = form.variable.name.trim()
  const changes: RepoChanges = {
    ...(form.tester !== saved.tester && { tester: form.tester }),
    ...(form.probe !== saved.probe && { probe: form.probe }),
    ...(form.terminal !== saved.terminal && { terminal: form.terminal }),
    ...(form.voice !== saved.voice && { voice: form.voice }),
    ...(!sameAddress && { network }),
    ...(form.removed.length > 0 && { env_remove: form.removed }),
    ...((variable || form.variable.value) && { env_set: { [variable]: form.variable.value } }),
  }
  const changed = Object.keys(changes).length > 0
  const reachable = isOpen(network ?? machine.network)
  const incomplete = form.own && lacksAddress(form.network)

  function save() {
    if (!changed || incomplete) return
    clearError()
    if (changes.env_set && !variable) { setMistake('Type the name of the variable.'); return }
    if (changes.env_set && !form.variable.value) { setMistake(`Type a value for ${variable}.`); return }
    act({
      doing: 'Saving…',
      call: () => api.saveRepoSettings(repo.slug, changes),
      // The typed value goes with the rest of the old form.
      onDone: now => { setSaved(now); setForm(asTyped(now, machine)); mark() },
    })
  }

  function changeVariable(env: string) {
    const typedName = form.variable.name.trim()
    const halfTyped = form.variable.value !== '' || (typedName !== '' && !saved.env_names.includes(typedName))
    if (typedName !== env && halfTyped) setMistake(`Save or clear ${typedName || 'the value'} first.`)
    else if (typedName !== env) set({ variable: { name: env, value: '' } })
    valueField.current?.focus()
  }

  return (
    <Dialog title={`Settings of ${name}`} busy={sending} unsaved={changed} onClose={onClose}>
      <form className="settings" onSubmit={event => { event.preventDefault(); save() }}>
        <fieldset disabled={pending}>
          <OrMachine label="Terminal" machine={machine.terminal} value={form.terminal}
            hint="A terminal in the dashboard, which can run any command on this machine."
            onChange={terminal => set({ terminal })} />
          <OrMachine label="Voice" machine={machine.voice} value={form.voice}
            hint="Speak to the terminal instead of typing." onChange={voice => set({ voice })} />
          <VoiceNotes service={machine.voice_service} voice={form.voice ?? machine.voice}
            terminal={form.terminal ?? machine.terminal} />

          <h3>Sharing</h3>
          <Switch label="Testers" checked={form.tester} onChange={tester => set({ tester })}
            hint="People with the tester token can check the tasks you share with them. They get no terminal and cannot start or stop anything." />
          <Switch label="Probe" checked={form.probe} onChange={probe => set({ probe })}
            hint="A second token with the same rights, which also shows your probe tasks." />
          {(form.tester || form.probe) && !reachable && (
            <p className="settings-note">
              This has no effect until the repo can be reached from other devices.
            </p>
          )}

          <h3>Address</h3>
          <Switch label="Use this machine's address" checked={!form.own} onChange={same => set({ own: !same })}
            hint={isOpen(machine.network)
              ? 'Other devices can reach it, as set in the Settings of this page.'
              : 'Only this computer can reach it, as set in the Settings of this page.'} />
          {form.own && (
            <div className="settings-own">
              <NetworkFields value={form.network} saved={saved.network ?? machine.network}
                password={machine.terminal_password} tailscale={tailscale === undefined ? machine.tailscale : tailscale} what="this repo"
                onChange={next => set({ network: next })} />
            </div>
          )}

          <h3>Environment</h3>
          <p className="field-hint">
            Variables the repo starts with, for its terminal and services. Their values are never shown again.
          </p>
          {saved.env_names.length > 0 && (
            <ul className="env-names">
              {saved.env_names.map(env => {
                const removed = form.removed.includes(env)
                return (
                  <li key={env}>
                    <code>{env}</code>
                    {removed && <span className="repo-note">Removed when you save</span>}
                    {!removed && (
                      <button type="button" className="link-button" aria-label={`Change ${env}`}
                        onClick={() => changeVariable(env)}>
                        Change
                      </button>
                    )}
                    <button type="button" className="link-button" aria-label={`${removed ? 'Keep' : 'Remove'} ${env}`}
                      onClick={() => set({
                        removed: removed ? form.removed.filter(n => n !== env) : [...form.removed, env],
                      })}>
                      {removed ? 'Keep' : 'Remove'}
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
          <div className="env-add">
            <Field label="Name">
              {props => (
                <input {...props} {...EXACT} value={form.variable.name} placeholder="API_KEY"
                  onChange={event => set({ variable: { ...form.variable, name: event.target.value } })} />
              )}
            </Field>
            <Field label="Value">
              {props => (
                <input {...props} {...EXACT} type="password" ref={valueField} value={form.variable.value}
                  onChange={event => set({ variable: { ...form.variable, value: event.target.value } })}
                  onPaste={event => {
                    if (!/[\r\n]/.test(event.clipboardData.getData('text').trim())) return
                    event.preventDefault()
                    setMistake('This field cannot hold a value with line breaks, so nothing was pasted.')
                  }} />
              )}
            </Field>
          </div>
        </fieldset>
        {!sameAddress && !api.isLoopback(page.hostname) && (
          <p className="settings-note" role="status">
            After the restart, {name} may no longer be reachable from this device.
          </p>
        )}
        <button type="submit" className="button" disabled={pending || !changed || incomplete}>{doing ?? 'Save'}</button>
      </form>
      {/* Outside the form: the password prompt is one itself. */}
      {shown}
      {mistake && <p className="repo-error" role="alert">{mistake}</p>}
      {done && !pending && (
        <p className="settings-saved" role="status">
          Saved. {stale
            ? `Whether ${name} needs a restart could not be checked. This page keeps trying.`
            : whenItCounts(repo)}
        </p>
      )}
    </Dialog>
  )
}

function whenItCounts(repo: Repo): string {
  if (repo.restart_needed) return `Restart to apply, with the button in the row of ${repo.name}.`
  if (repo.state === 'running_elsewhere') {
    return `${repo.name} was started in a terminal: stop it and start it from this page to use these settings.`
  }
  return repo.state === 'running' ? '' : 'It counts from the next start.'
}

/** On, off, or whatever the machine says. */
function OrMachine({ label, hint, machine, value, onChange }: {
  label: string
  hint: string
  machine: boolean
  value: boolean | null
  onChange: (value: boolean | null) => void
}) {
  return (
    <Field label={label} hint={hint}>
      {props => (
        <select {...props} value={value === null ? 'machine' : value ? 'on' : 'off'}
          onChange={event => onChange(event.target.value === 'machine' ? null : event.target.value === 'on')}>
          <option value="machine">Use this machine's setting ({machine ? 'on' : 'off'})</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </select>
      )}
    </Field>
  )
}
