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
 *  no padding, of compact JSON with keys in repo, port, secure, token, pair order). */
export function pairAllUrl(host: string, servers: PairAllInfo['servers']): string {
  const compact = JSON.stringify(
    servers.map(s => ({ repo: s.repo, port: s.port, secure: s.secure, token: s.token, pair: s.pair })),
  )
  const bytes = new TextEncoder().encode(compact)
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  const all = btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `eyeball://connect?host=${encodeURIComponent(host)}&all=${all}`
}
