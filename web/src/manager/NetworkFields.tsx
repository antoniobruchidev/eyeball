import type { ReactNode } from 'react'
import { EXACT } from './fields'
import { isOpen, type TypedNetwork } from './network'
import type { Network } from './types'

interface Props {
  value: TypedNetwork
  onChange: (value: TypedNetwork) => void
  /** The address as saved: what the switch goes back to. */
  saved: Network
  /** Whether a terminal password is set on the machine. */
  password: boolean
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

export function NetworkFields({ value, onChange, saved, password, what }: Props) {
  const { open } = value
  const set = (part: Partial<TypedNetwork>) => onChange({ ...value, ...part })

  // Back to the address it had, which may be neither of these two.
  const turn = (on: boolean) =>
    set({ open: on, host: isOpen(saved) === on ? saved.host : on ? '0.0.0.0' : '127.0.0.1' })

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
      {open && !(value.cert.trim() && value.key.trim()) && (
        <p className="settings-note">
          The connection is not encrypted by Eyeball itself, so use it only over a private network
          such as Tailscale.
        </p>
      )}
      {!open && (value.cert.trim() || value.key.trim()) && (
        <p className="settings-note">
          Saving this also removes the certificate and key: https is only for other devices.
        </p>
      )}
      {open && (
        <Field label="Address to listen on" hint="0.0.0.0 is every address of this machine.">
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
