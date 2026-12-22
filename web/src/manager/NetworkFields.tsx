import type { ReactNode } from 'react'
import { EXACT } from './fields'
import { isOneAddress, isOpen, isWildcard, lacksAddress, type TypedNetwork } from './network'
import type { Network } from './types'

interface Props {
  value: TypedNetwork
  onChange: (value: TypedNetwork) => void
  /** The address as saved: what the switch goes back to. */
  saved: Network
  /** Whether a terminal password is set on the machine. */
  password: boolean
  /** This computer's Tailscale address now; null while it is not connected. */
  tailscale: string | null
  /** What the switch opens and closes: "this page and your repos". */
  what: string
}

/** A field with its explanation, which is not part of its name. */
export function Field({ label, hint, children }: {
  label: string
  hint?: ReactNode
  children: (props: { id: string; 'aria-describedby'?: string }) => ReactNode
}) {
  // Only one settings dialog is open at a time, so the label is enough of an id.
  const id = `field-${label.toLowerCase().replace(/\W+/g, '-')}`
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({ id, 'aria-describedby': hint ? `${id}-hint` : undefined })}
      {hint && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
    </div>
  )
}

export function Switch({ label, hint, checked, onChange, role }: {
  label: string
  hint?: ReactNode
  checked: boolean
  onChange: (checked: boolean) => void
  role?: 'switch'
}) {
  const id = `switch-${label.toLowerCase().replace(/\W+/g, '-')}`
  return (
    <div className="switch">
      <input type="checkbox" id={id} role={role} checked={checked}
        aria-describedby={hint ? `${id}-hint` : undefined} onChange={event => onChange(event.target.checked)} />
      <div>
        <label htmlFor={id}>{label}</label>
        {hint && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
      </div>
    </div>
  )
}

function Choice({ label, checked, onChoose }: { label: string; checked: boolean; onChoose: () => void }) {
  return (
    <label>
      <input type="radio" name="reachable-from" checked={checked} onChange={onChoose} />
      {label}
    </label>
  )
}

export function NetworkFields({ value, onChange, saved, password, tailscale, what }: Props) {
  const { open } = value
  const set = (part: Partial<TypedNetwork>) => onChange({ ...value, ...part })

  // Back to the address it had; a new choice starts from the narrower one.
  const turn = (on: boolean) => {
    const host = isOpen(saved) === on ? saved.host : on ? 'tailscale' : '127.0.0.1'
    set({ open: on, host, one: isOneAddress({ host }) })
  }
  // A saved `::` is every network too, and stays as it was written.
  const every = isWildcard(saved.host) ? saved.host : '0.0.0.0'

  const wildcard = isWildcard(value.host.trim())
  const encrypted = !!(value.cert.trim() && value.key.trim())
  // What there is to know about the choice made.
  const warning = value.host === 'tailscale' && !value.one
    ? tailscale === null && 'Tailscale is not connected, so other devices cannot reach this computer yet.'
    : encrypted
      // https never listens on every address: see docs/tls.md.
      ? wildcard && 'With a certificate, other devices reach this computer over Tailscale only.'
      : wildcard
        ? 'Anyone on the same Wi-Fi, or on the internet if this computer has a public address, can see the '
          + 'login page, and the connection is not encrypted.'
        : value.one && 'The connection is not encrypted by Eyeball itself, so use it only over a private '
          + 'network such as Tailscale.'

  return (
    <>
      <Switch label="Reach from other devices" role="switch" checked={open} onChange={turn}
        hint={open
          ? `Your phone and other computers can open ${what}. You let each new device in yourself.`
          : `Only this computer can open ${what}.`} />
      {open && !password && (
        <p className="settings-note">
          No terminal password is set. Until you set one, other devices can look, but cannot approve
          devices, or start or stop anything. Run <code>eyeball terminal-password</code> on this machine.
        </p>
      )}
      {open && (
        <fieldset className="reachable" aria-describedby={warning ? 'reachable-from-note' : undefined}>
          <legend>Reachable from</legend>
          <Choice label="Tailscale only" checked={!value.one && value.host === 'tailscale'}
            onChoose={() => set({ host: 'tailscale', one: false })} />
          <Choice label="Every network this computer is on" checked={!value.one && wildcard}
            onChoose={() => set({ host: every, one: false })} />
          <Choice label="One address" checked={value.one}
            onChoose={() => set({ host: isOneAddress(saved) ? saved.host : '', one: true })} />
        </fieldset>
      )}
      {open && warning && <p className="settings-note" id="reachable-from-note">{warning}</p>}
      {!open && (value.cert.trim() || value.key.trim()) && (
        <p className="settings-note">
          Saving this also removes the certificate and key: https is only for other devices.
        </p>
      )}
      {open && value.one && (
        <Field label="Address to listen on"
          hint={lacksAddress(value) ? 'Type the address to listen on.' : 'An IP address of this machine.'}>
          {props => <input {...props} {...EXACT} value={value.host} onChange={e => set({ host: e.target.value })} />}
        </Field>
      )}
      {open && !isOpen(value) && (
        <p className="settings-note">
          This is an address of this computer only: other devices cannot reach it.
        </p>
      )}
      <Field label="Allowed host names"
        hint="The names other devices use for this machine, one per line. IP addresses always work. With a certificate, put its name first.">
        {props => (
          <textarea {...props} {...EXACT} rows={2} value={value.names} placeholder="my-box.example.ts.net"
            onChange={e => set({ names: e.target.value })} />
        )}
      </Field>
      {open && (
        <>
          <Field label="Certificate file" hint="For https: the full paths of the certificate and its key. Leave both empty for http.">
            {props => <input {...props} {...EXACT} value={value.cert} onChange={e => set({ cert: e.target.value })} />}
          </Field>
          <Field label="Key file">
            {props => <input {...props} {...EXACT} value={value.key} onChange={e => set({ key: e.target.value })} />}
          </Field>
        </>
      )}
    </>
  )
}
