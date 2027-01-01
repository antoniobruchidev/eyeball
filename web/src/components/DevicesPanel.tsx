import { useEffect, useRef, useState, type ReactNode } from 'react'
import * as api from '../lib/api'
import { relativeTime } from '../lib/devices'
import { useSettled } from '../lib/useSettled'
import type { Device, DeviceList, TokenKind } from '../types'
import { useGatedAction } from './useGatedAction'

interface Props {
  list: DeviceList
  now?: number
  onChanged: () => void
  onConnectPhone: () => void
  /** For the repo manager: a rotation there is for every repo, and the new
   * token is shown only by what hands it out. */
  machineWide?: boolean
  /** What is said above the panel, which moves as that comes and goes. */
  above?: string | null
  /** What else belongs to who may do what, below the devices. */
  children?: ReactNode
}

const KINDS: TokenKind[] = ['owner', 'tester', 'probe']

type Rotation =
  | { step: 'confirm'; kind: TokenKind }
  | { step: 'done'; kind: TokenKind; token: string }

/** Whether `id` is one of the records an entry stands for. Which of them gives
 * the entry its own id changes when the same device adds another. */
const standsFor = (device: Device, id: string) => device.id === id || !!device.ids?.includes(id)

export function DevicesPanel({ list, now, onChanged, onConnectPhone, machineWide = false, above, children }: Props) {
  const [rotation, setRotation] = useState<Rotation | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [asked, setAsked] = useState<string | null>(null)
  const forgetting = asked === null ? undefined : list.devices.find(d => standsFor(d, asked))
  // A row more or less moves the buttons below the table, too.
  const settled = useSettled([above, rotation?.step, forgetting && asked, ...list.devices.map(d => d.id)].join())

  // Its device has gone: the question must not come back with it.
  const gone = asked !== null && !forgetting
  useEffect(() => { if (gone) setAsked(null) }, [gone])

  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e))

  // A lockout does not move the devices stream: refetch after a refusal.
  const { run, prompt } = useGatedAction(onChanged)

  function rotate(kind: TokenKind) {
    setError(null)
    run(
      () => api.rotateToken(kind),
      r => { setRotation({ step: 'done', kind, token: r.token }); onChanged() },
      fail,
    )
  }

  function clearLockout(id: string) {
    setError(null)
    run(() => api.clearLockout(id), onChanged, fail)
  }

  function forget(id: string) {
    setError(null)
    setAsked(null)
    api.forgetDevice(id).then(onChanged, fail)
  }

  /** An owner device is signed out of every repo, so that is asked first. */
  function askToForget(device: Device) {
    if (device.kind !== 'owner' || device.state !== 'allowed') { forget(device.id); return }
    setError(null)
    setRotation(null)
    setAsked(device.id)
  }

  const loginLink = (token: string) => `${window.location.origin}/login?token=${token}`

  return (
    <div className="devices">
      {list.devices.length === 0 ? (
        <p className="modal-note">No devices yet.</p>
      ) : (
        <table className="devices-table">
          <thead>
            <tr>
              <th>Name</th><th>Token</th><th>State</th><th>Last seen</th>
              <th>First IP</th><th>Last IP</th><th />
            </tr>
          </thead>
          <tbody>
            {list.devices.map(d => (
              <tr key={d.id}>
                <td>{d.name}{(d.count ?? 1) > 1 && <span className="devices-count"> {d.count} repos</span>}
                  {d.this_device && <span className="devices-count"> this device</span>}</td>
                <td>{d.kind}</td>
                <td>{d.state}{d.locked_out && ' · Locked out'}</td>
                <td>{relativeTime(d.last_seen, now)}</td>
                <td>{d.first_ip}</td>
                <td>{d.last_ip}</td>
                <td>
                  {d.locked_out && (
                    <button type="button" onClick={() => clearLockout(d.id)}>Clear lockout</button>
                  )}
                  <button type="button" onClick={() => askToForget(d)}>Forget</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {forgetting && asked !== null && (
        <ForgetQuestion key={asked} device={forgetting} settled={settled}
          onYes={() => forget(asked)} onNo={() => setAsked(null)} />
      )}

      <div className="devices-rotate">
        {KINDS.filter(k => list.tokens[k]).map(k => (
          <button key={k} type="button"
            onClick={() => { setError(null); setCopied(false); setAsked(null); setRotation({ step: 'confirm', kind: k }) }}>
            Rotate {k} token
          </button>
        ))}
      </div>

      {rotation?.step === 'confirm' && (
        <div className="devices-confirm" role="group" aria-label="Confirm rotate">
          <p>
            {machineWide ? (
              'Rotate the owner token? Every phone and browser will need to connect again, for every repo.'
            ) : (
              <>
                Rotate the {rotation.kind} token? Everyone using it is signed out and its devices are forgotten.
                {rotation.kind === 'owner' && ' Your phone will need the Connect phone QR code again.'}
              </>
            )}
          </p>
          <button type="button" onClick={() => { if (!machineWide || settled()) rotate(rotation.kind) }}>Rotate</button>
          <button type="button" onClick={() => setRotation(null)}>Cancel</button>
        </div>
      )}

      {rotation?.step === 'done' && machineWide && (
        <div className="devices-confirm" role="status">
          <p>
            There is a new owner token. This browser stays signed in. Connect your phones again with
            Connect phone, and other computers with a new link.
          </p>
          <button type="button" onClick={onConnectPhone}>Connect phone</button>
          <button type="button" onClick={() => setRotation(null)}>Done</button>
        </div>
      )}

      {rotation?.step === 'done' && !machineWide && (
        <div className="devices-confirm" role="status">
          <p>New {rotation.kind} token:</p>
          <p><code>{rotation.token}</code></p>
          <p><code>{loginLink(rotation.token)}</code></p>
          <button type="button" onClick={() => {
            navigator.clipboard?.writeText(loginLink(rotation.token)).then(
              () => setCopied(true), () => {})
          }}>{copied ? 'Copied' : 'Copy'}</button>
          {rotation.kind === 'owner' && (
            <button type="button" onClick={onConnectPhone}>Connect phone</button>
          )}
          <button type="button" onClick={() => setRotation(null)}>Done</button>
        </div>
      )}

      {prompt}
      {error && <p className="modal-error">{error}</p>}
      {children}
    </div>
  )
}

/** The focus goes to the question, never to its answer. */
function ForgetQuestion({ device, settled, onYes, onNo }: {
  device: Device
  settled: () => boolean
  onYes: () => void
  onNo: () => void
}) {
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => { panel.current?.focus() }, [])
  return (
    <div className="devices-confirm devices-forget" role="group" aria-label={`Forget ${device.name}?`}
      tabIndex={-1} ref={panel}>
      <p>
        Forget {device.name}? {device.this_device
          ? 'This is the device you are using: it signs this browser out of every repo on this machine. '
          : 'It is signed out of every repo on this machine. '}
        To come back it must be approved again.
      </p>
      <button type="button" aria-label={`Forget ${device.name}`}
        onClick={() => { if (settled()) onYes() }}
        // Enter held down is a click for every repeat.
        onKeyDown={event => { if (event.repeat) event.preventDefault() }}>
        Forget
      </button>
      <button type="button" onClick={onNo}>Cancel</button>
    </div>
  )
}
