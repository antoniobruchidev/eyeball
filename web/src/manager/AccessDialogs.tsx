import { useState } from 'react'
import { PhoneCode } from '../components/ConnectPhone'
import { DevicesPanel } from '../components/DevicesPanel'
import * as api from './api'
import { Dialog } from './Dialog'
import { useAction } from './useAction'
import { useCopy } from './useCopy'
import { useLoaded } from './useLoaded'

/** What the page knows about other devices; null before it does. */
export type Devices = Awaited<ReturnType<typeof api.fetchDevices>>

interface Props {
  devices: Devices | null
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

export function DevicesDialog({ devices, onChanged, onConnectPhone, onClose, ...closed }: Props & {
  onChanged: () => Promise<unknown>
  onConnectPhone: () => void
}) {
  return (
    <Dialog title="Devices" onClose={onClose}>
      {devices === null && <p className="modal-note">Loading…</p>}
      {devices === 'this_machine_only' && <ThisMachineOnly {...closed} so="there are no devices to let in" />}
      {devices !== null && devices !== 'this_machine_only' && (
        <DevicesPanel machineWide list={devices} onChanged={() => void onChanged()} onConnectPhone={onConnectPhone} />
      )}
    </Dialog>
  )
}

/** The code is in this component only, so closing it forgets the tokens. */
export function PhoneDialog({ devices, onClose, ...closed }: Props) {
  const { value, waiting } = useLoaded(api.fetchPhoneLinks)
  return (
    <Dialog title="Connect phone" onClose={onClose}>
      {devices === 'this_machine_only' && (
        <ThisMachineOnly {...closed} so="a phone can connect only to repos with an address of their own" />
      )}
      {value === null ? waiting : <PhoneCode link={null} error={null} all={value} />}
    </Dialog>
  )
}

const nothingToRefresh = async () => {}

export function LinkDialog({ devices, onClose, ...closed }: Props) {
  const [url, setUrl] = useState<string | null>(null)
  const { act, doing, pending, shown } = useAction(nothingToRefresh)
  return (
    <Dialog title="Open on another computer" onClose={onClose}>
      {devices === 'this_machine_only' ? <ThisMachineOnly {...closed} so="there is no link for another computer" /> : (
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
