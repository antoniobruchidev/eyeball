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
  onClose: () => void
}

function qrSvg(text: string): string {
  const qr = qrcode(0, 'M')
  qr.addData(text)
  qr.make()
  return qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
}

/** Presentational: the header button fetches the link and owns it. */
export function ConnectPhone({ link, error, prompt, all, onClose }: Props) {
  // The default is derived, not initial state: the dialog mounts before the
  // link arrives, and an edit must win over it once it has.
  const [edited, setEdited] = useState<string | null>(null)
  const [allOn, setAllOn] = useState(false)
  const pairAll = all && allOn ? all : null
  // Pair-all defaults to the one name every sibling accepts, which the server
  // worked out; this server's first address may be one only it allows.
  const host = edited ?? (pairAll ? pairAll.host ?? '' : link?.hosts[0] ?? '')
  const needHost = pairAll !== null && edited === null && pairAll.host === null
  // qrcode-generator throws when the data exceeds the largest QR; a host with
  // many repos can. Catch it here so render never throws, and say why.
  let qr = ''
  let tooMany = false
  if (link && !needHost) {
    try {
      qr = qrSvg(pairAll ? pairAllUrl(host, pairAll.servers) : phoneLinkUrl({ ...link, host }))
    } catch {
      tooMany = true
    }
  }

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
        {error && <p className="modal-error">{error}</p>}
        {prompt}
        {!error && !link && !prompt && <p className="modal-note">Loading…</p>}
        {link && (
          <>
            <p className="modal-note">
              Scan with the phone's camera. Anyone who sees this code can use your token.
            </p>
            <div
              className="phone-qr"
              aria-label="QR code"
              dangerouslySetInnerHTML={{ __html: qr }}
            />
            {needHost && (
              <p className="modal-note">
                The repos on this host accept no common host name. Type a host every repo accepts.
              </p>
            )}
            {tooMany && <p className="modal-error">Too many repos for one code. Turn off "All repos on this host".</p>}
            <label className="phone-field">
              Host
              <input
                aria-label="Host"
                value={host}
                onChange={event => setEdited(event.target.value)}
                list="phone-hosts"
              />
              <datalist id="phone-hosts">
                {link.hosts.map(h => <option key={h} value={h}>{h}</option>)}
              </datalist>
            </label>
            {all && (
              <label className="phone-field">
                <input type="checkbox" checked={allOn} onChange={event => setAllOn(event.target.checked)} />
                {' '}All repos on this host
              </label>
            )}
            {all && allOn && all.skipped.length > 0 && (
              <ul className="modal-note" aria-label="Skipped repos">
                {all.skipped.map(s => <li key={s.repo}>{s.repo}: {s.reason}</li>)}
              </ul>
            )}
            <dl className="phone-details">
              <dt>Port</dt><dd><code>{link.port}</code></dd>
              <dt>Token</dt><dd><code>{link.token}</code></dd>
            </dl>
          </>
        )}
      </div>
    </div>
  )
}
