import type { PortsChange } from './types'

/** That a repo lost its ports to somebody else, and what still names them. */
export function PortsChanged({ change }: { change: PortsChange | null | undefined }) {
  if (!change) return null
  const old = change.old.join(' and ')
  return (
    <p className="settings-note">
      {old === '' ? 'Its ports could not be used' : `Its ports ${old} are taken`}, so it now has{' '}
      {change.new.join(' and ')}. Connect your phones to it again, and change firewall rules and bookmarks
      that name the old ones.
    </p>
  )
}
