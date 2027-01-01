import { useState } from 'react'
import { QrCode } from '../components/ConnectPhone'
import { DevicesPanel } from '../components/DevicesPanel'
import { LockTimes } from '../components/LockTimes'
import { errorCopy } from '../components/UnlockPrompt'
import { qrSvg } from '../lib/qr'
import * as api from './api'
import { Dialog } from './Dialog'
import type { DeviceList } from '../types'
import { useAction } from './useAction'
import { useCopy } from './useCopy'
import { useLoaded } from './useLoaded'

interface Props {
  /** Whether other devices do not reach the manager. */
  alone: boolean
  /** Why the manager does not listen where its settings say. */
  networkError: string | null
  onSettings: () => void
  onClose: () => void
}

/** Why there is nothing to do with other devices, and where to change it. */
function ThisMachineOnly({ so, networkError, onSettings }: Pick<Props, 'networkError' | 'onSettings'> & { so: string }) {
  return (
    <div className="settings-note">
      <p>The repo manager answers only on this machine, so {so}.</p>
      <p>{networkError ?? 'Turn on "Reach from other devices" in Settings, then restart the manager.'}</p>
      <button type="button" className="button" onClick={onSettings}>Open Settings</button>
    </div>
  )
}

export function DevicesDialog({ alone, devices, problem, onChanged, onConnectPhone, onClose, ...closed }: Props & {
  /** null while there is no answer yet, or none that could be used. */
  devices: DeviceList | null
  /** Why the last try to fetch them failed. */
  problem: unknown
  onChanged: () => Promise<unknown>
  onConnectPhone: () => void
}) {
  const note = alone || problem === null ? null
    : `${devices === null ? 'The devices cannot be shown.' : 'This list may be out of date.'} ${errorCopy(problem)} Trying again.`
  return (
    <Dialog title="Devices" onClose={onClose}>
      {alone && <ThisMachineOnly {...closed} so="there are no devices to let in" />}
      {note !== null && <p className="settings-note" role="status">{note}</p>}
      {!alone && note === null && devices === null && <p className="modal-note">Loading…</p>}
      {devices !== null && (
        <DevicesPanel machineWide above={note} list={devices} onChanged={() => void onChanged()}
          onConnectPhone={onConnectPhone}>
          <LockTimes />
        </DevicesPanel>
      )}
    </Dialog>
  )
}

export function PhoneDialog({ alone, tailscaleOff, onClose, ...closed }: Props & { tailscaleOff: boolean }) {
  return (
    <Dialog title="Connect phone" onClose={onClose}>
      {alone ? (
        <ThisMachineOnly {...closed}
          so="a phone can connect only to a repo with an address of its own, from that repo's dashboard" />
      ) : <PhoneCode tailscaleOff={tailscaleOff} />}
    </Dialog>
  )
}

/** The link is in this component only, so closing the dialog forgets the token. */
function PhoneCode({ tailscaleOff }: { tailscaleOff: boolean }) {
  const { value, waiting } = useLoaded(api.fetchPhoneLink)
  if (value === null) return waiting
  return (
    <>
      {tailscaleOff && (
        <p className="modal-note">Tailscale is not connected, so a phone cannot reach this computer yet.</p>
      )}
      <p className="modal-note">
        One code for this computer and all its repos, also those you add later. Scan with the phone's
        camera. Anyone who sees this code can use your token.
      </p>
      <QrCode svg={qrSvg(value.link)} />
      <p className="modal-note">Needs version {value.app} of the app. The phone will connect to {value.host}.</p>
    </>
  )
}

const nothingToRefresh = async () => {}

export function LinkDialog({ alone, onClose, ...closed }: Props) {
  const [url, setUrl] = useState<string | null>(null)
  const { act, doing, pending, shown } = useAction(nothingToRefresh)
  return (
    <Dialog title="Open on another computer" onClose={onClose}>
      {alone ? <ThisMachineOnly {...closed} so="there is no link for another computer" /> : (
        <div className="login-link">
          <p>
            Open the link in the browser of the other computer. Anyone with the link can ask to be let
            in, and a new device still needs your approval, on this page or in a repo's dashboard.
          </p>
          {url === null ? (
            <button type="button" className="button" disabled={pending}
              onClick={() => act({ doing: 'Loading…', call: api.fetchLoginLink, onDone: r => setUrl(r.url) })}>
              {doing ?? 'Show the link'}
            </button>
          ) : <Link url={url} />}
          {shown}
        </div>
      )}
    </Dialog>
  )
}

function Link({ url }: { url: string }) {
  const { copy, label, refused } = useCopy(url, 'link')
  return (
    <>
      <code className="repo-command">{url}</code>
      <button type="button" className="button" onClick={copy}>{label}</button>
      {refused && <p role="status">{refused}</p>}
    </>
  )
}
