import { useState, type ReactNode } from 'react'
import qrcode from 'qrcode-generator'
import { pairAllUrl, phoneLinkUrl, type PairAllInfo } from '../lib/phoneLink'

export interface PhoneLinkInfo {
  hosts: string[]
  port: number
  secure: boolean
  token: string
  pair?: string
}

interface Props {
  link: PhoneLinkInfo | null
  error: string | null
  /** The unlock prompt (or lockout message) when the server gated the link. */
  prompt?: ReactNode
  /** Every repo on this host; absent when the server refused (remote viewer). */
  all?: PairAllInfo | null
  /** The repo manager waits for Tailscale; it has no link that could tell. */
  tailscaleOff?: boolean
  onClose: () => void
}

function qrSvg(text: string): string {
  const qr = qrcode(0, 'M')
  qr.addData(text)
  qr.make()
  return qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
}

/** Presentational: the header button fetches the link and owns it. */
export function ConnectPhone({ onClose, ...code }: Props) {
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label="Connect phone"
        tabIndex={-1}
        onClick={event => event.stopPropagation()}
      >
        <div className="modal-head">
          <h2 className="modal-title">Connect phone</h2>
          <button type="button" onClick={onClose}>Close</button>
        </div>
        <PhoneCode {...code} />
      </div>
    </div>
  )
}

/** What is in the dialog. The repo manager has no link of its own, only the
 * one to every repo. */
export function PhoneCode({ link, error, prompt, all, tailscaleOff }: Omit<Props, 'onClose'>) {
  // The default is derived, not initial state: the dialog mounts before the
  // link arrives, and an edit must win over it once it has.
  const [edited, setEdited] = useState<string | null>(null)
  const [allOn, setAllOn] = useState(false)
  const onlyAll = link === null && !!all
  const pairAll = all && (allOn || onlyAll) ? all : null
  // Pair-all defaults to the one name every sibling accepts, which the server
  // worked out; this server's first address may be one only it allows.
  const host = edited ?? (pairAll ? pairAll.host ?? '' : link?.hosts[0] ?? '')
  // No address a phone could dial: the server lists none while it waits for
  // Tailscale, unless a name for this computer is set.
  const nowhere = !host && (link?.hosts.length === 0 || !!tailscaleOff)
  const needHost = !nowhere && pairAll !== null && edited === null && pairAll.host === null
  const nothing = onlyAll && all.servers.length === 0
  // qrcode-generator throws when the data exceeds the largest QR; a host with
  // many repos can. Catch it here so render never throws, and say why.
  let qr = ''
  let tooMany = false
  if ((link || onlyAll) && host && !nothing) {
    try {
      qr = qrSvg(pairAll ? pairAllUrl(host, pairAll.servers) : phoneLinkUrl({ ...link!, host }))
    } catch {
      tooMany = true
    }
  }

  return (
    <>
      {error && <p className="modal-error">{error}</p>}
      {prompt}
      {!error && !link && !onlyAll && !prompt && <p className="modal-note">Loading…</p>}
      {nothing && (
        <p className="modal-note">
          There is no repo a phone can connect to. The repo must be running, and other devices must be
          able to reach it: turn on "Reach from other devices" in Settings, then restart the repo.
        </p>
      )}
      {(link || onlyAll) && !nothing && (
        <>
          {(nowhere || tailscaleOff) && (
            <p className="modal-note">Tailscale is not connected, so a phone cannot reach this computer yet.</p>
          )}
          {qr && (
            <p className="modal-note">
              {onlyAll && 'One code for every running repo that other devices can reach. '}
              Scan with the phone's camera. Anyone who sees this code can use your token.
            </p>
          )}
          {!host && !nowhere && !needHost && <p className="modal-note">Type a host to get a code.</p>}
          {qr && (
            <div
              className="phone-qr"
              aria-label="QR code"
              dangerouslySetInnerHTML={{ __html: qr }}
            />
          )}
          {needHost && (
            <p className="modal-note">
              The repos on this host accept no common host name. Type a host every repo accepts.
              {onlyAll && " Or add this machine's name to the allowed host names in Settings, then restart the repos."}
            </p>
          )}
          {tooMany && (
            <p className="modal-error">
              Too many repos for one code. {onlyAll
                ? 'Open a repo and use Connect phone there.'
                : 'Turn off "All repos on this host".'}
            </p>
          )}
          <label className="phone-field">
            Host
            <input
              aria-label="Host"
              value={host}
              onChange={event => setEdited(event.target.value)}
              list="phone-hosts"
            />
            <datalist id="phone-hosts">
              {link?.hosts.map(h => <option key={h} value={h}>{h}</option>)}
            </datalist>
          </label>
          {all && link && (
            <label className="phone-field">
              <input type="checkbox" checked={allOn} onChange={event => setAllOn(event.target.checked)} />
              {' '}All repos on this host
            </label>
          )}
        </>
      )}
      {pairAll && pairAll.skipped.length > 0 && (
        <>
          {onlyAll && <p className="modal-note">Not in the code:</p>}
          <ul className="modal-note" aria-label="Skipped repos">
            {pairAll.skipped.map(s => <li key={s.repo}>{s.repo}: {s.reason}</li>)}
          </ul>
        </>
      )}
      {link && (
        <dl className="phone-details">
          <dt>Port</dt><dd><code>{link.port}</code></dd>
          <dt>Token</dt><dd><code>{link.token}</code></dd>
        </dl>
      )}
    </>
  )
}
