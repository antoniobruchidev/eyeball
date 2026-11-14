export interface PhoneLink {
  host: string
  port: number
  secure: boolean
  token: string
  /** One-time pairing code: scanning the QR is what approves the phone. */
  pair?: string
}

/** The deep link the phone's camera opens. The host goes in as-is (IPv6
 *  literals unbracketed); the phone brackets it when it builds a URL. */
export function phoneLinkUrl(l: PhoneLink): string {
  return (
    `eyeball://connect?host=${encodeURIComponent(l.host)}&port=${l.port}` +
    `&secure=${l.secure ? 1 : 0}&token=${encodeURIComponent(l.token)}` +
    (l.pair ? `&pair=${encodeURIComponent(l.pair)}` : '')
  )
}

export interface PairAllInfo {
  host: string | null
  servers: { repo: string; port: number; secure: boolean; token: string; pair: string }[]
  skipped: { repo: string; port: number; reason: string }[]
}

/** The pair-all deep link: same bytes as the server's `pairall.link` (base64url,
 *  no padding, of compact JSON with keys in repo, port, secure, token, pair order).
 *  Python's json.dumps defaults to ensure_ascii, which escapes every UTF-16 code
 *  unit outside printable ASCII (DEL and up; astral characters as a surrogate
 *  pair) as lowercase \uXXXX; JSON.stringify already escapes the control
 *  characters the same way, so only the rest needs escaping here. */
export function pairAllUrl(host: string, servers: PairAllInfo['servers']): string {
  const compact = JSON.stringify(
    servers.map(s => ({ repo: s.repo, port: s.port, secure: s.secure, token: s.token, pair: s.pair })),
  ).replace(/[\u007f-\uffff]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'))
  const bytes = new TextEncoder().encode(compact)
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  const all = btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `eyeball://connect?host=${encodeURIComponent(host)}&all=${all}`
}
