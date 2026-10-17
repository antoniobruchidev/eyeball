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
