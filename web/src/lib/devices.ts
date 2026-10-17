import type { Device, DeviceReturn } from '../types'

/** The devices the owner has yet to answer. */
export function waiting(devices: Device[]): Device[] {
  return devices.filter(d => d.state === 'pending')
}

const key = (r: DeviceReturn) => `${r.device_id}@${r.at}`

/** Returns in `next` that `prev` did not have. The server keeps a window of
 * recent returns, so every refetch repeats the old ones; keying on the
 * device and the moment means the same device coming back later is still
 * news, but the same return seen twice is not. */
export function newReturns(prev: DeviceReturn[], next: DeviceReturn[]): DeviceReturn[] {
  const seen = new Set(prev.map(key))
  return next.filter(r => !seen.has(key(r)))
}

const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} ago`

/** "5 minutes ago" for an ISO stamp (what device records carry). */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const then = Date.parse(iso)
  if (!iso || Number.isNaN(then)) return 'never'
  const seconds = Math.max(0, Math.round((now - then) / 1000))
  if (seconds < 60) return 'just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return plural(minutes, 'minute')
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return plural(hours, 'hour')
  return plural(Math.floor(hours / 24), 'day')
}
