import { useState, type ReactNode } from 'react'
import qrcode from 'qrcode-generator'
import { phoneLinkUrl } from '../lib/phoneLink'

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
  onClose: () => void
}

function qrSvg(text: string): string {
  const qr = qrcode(0, 'M')
  qr.addData(text)
  qr.make()
  return qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
}

/** Presentational: the header button fetches the link and owns it. */
export function ConnectPhone({ link, error, prompt, onClose }: Props) {
  // The default is derived, not initial state: the dialog mounts before the
  // link arrives, and an edit must win over it once it has.
  const [edited, setEdited] = useState<string | null>(null)
  const host = edited ?? link?.hosts[0] ?? ''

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
              dangerouslySetInnerHTML={{
                __html: qrSvg(phoneLinkUrl({ ...link, host })),
              }}
            />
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
