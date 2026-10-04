import { useServiceLog } from '../lib/useServiceLog'

/** A service's log on its own, for the floating window it is detached into. */
export function ServiceLogWindow({ name }: { name: string }) {
  const logs = useServiceLog(name)
  return <pre className="service-log service-log--window">{logs ?? 'loading…'}</pre>
}
