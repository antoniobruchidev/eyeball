import { isLoopback } from './api'
import type { Network } from './types'

/** The address settings as they are typed. */
export interface TypedNetwork {
  /** The switch, which a half-typed address does not turn. */
  open: boolean
  /** "One address" is chosen, which what is typed in its field does not undo. */
  one: boolean
  host: string
  names: string
  cert: string
  key: string
}

export function typed(network: Network): TypedNetwork {
  return {
    open: isOpen(network),
    one: isOneAddress(network),
    host: network.host,
    names: network.allowed_hosts.join('\n'),
    cert: network.tls_cert ?? '',
    key: network.tls_key ?? '',
  }
}

/** Whether other devices reach a server that listens there. */
export const isOpen = (network: { host: string }) => !isLoopback(network.host.trim())

/** Whether other devices reach it at an address that is not one of the two
 * choices. */
export const isOneAddress = (network: { host: string }) =>
  isOpen(network) && network.host !== 'tailscale' && network.host !== '0.0.0.0'

/** What to save. https is for other devices, so an address for this computer
 * only takes no certificate. */
export function asNetwork(value: TypedNetwork): Network {
  const file = (path: string) => (value.open && path.trim()) || null
  return {
    host: value.host.trim(),
    allowed_hosts: value.names.split(/[\n,]/).map(name => name.trim()).filter(Boolean),
    tls_cert: file(value.cert),
    tls_key: file(value.key),
  }
}

export const sameNetwork = (a: Network, b: Network) =>
  a.host === b.host && a.tls_cert === b.tls_cert && a.tls_key === b.tls_key
  && a.allowed_hosts.join() === b.allowed_hosts.join()
