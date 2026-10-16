import { useState } from 'react'
import qrcode from 'qrcode-generator'
import { phoneLinkUrl } from '../lib/phoneLink'

export interface PhoneLinkInfo {
  hosts: string[]
  port: number
  secure: boolean
  token: string
}

interface Props {
  link: PhoneLinkInfo | null
  error: string | null
  onClose: () => void
  /** Overrides the prefilled host (the first address); for tests. */
  initialHost?: string
}

function qrSvg(text: string): string {
  const qr = qrcode(0, 'M')
  qr.addData(text)
  qr.make()
  return qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
}

/** Presentational: the header button fetches the link and owns it. */
export function ConnectPhone({ link, error, onClose, initialHost }: Props) {
  const [host, setHost] = useState(initialHost ?? link?.hosts[0] ?? '')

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
        {!error && !link && <p className="modal-note">Loading…</p>}
        {link && (
          <>
            <p className="modal-note">
              Scan with the phone's camera. Anyone who sees this code can use your token.
            </p>
            <div
              className="phone-qr"
              aria-label="QR code"
              dangerouslySetInnerHTML={{
                __html: qrSvg(phoneLinkUrl({ ...link, host })),
              }}
            />
            <label className="phone-field">
              Host
              <input
                value={host}
                onChange={event => setHost(event.target.value)}
                list="phone-hosts"
              />
              <datalist id="phone-hosts">
                {link.hosts.map(h => <option key={h} value={h}>{h}</option>)}
              </datalist>
            </label>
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
