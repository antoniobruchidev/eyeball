import type { PickerRole } from '../lib/roles'

interface Props {
  roles: PickerRole[]
  /** null is All. */
  pick: string | null
  count: (pick: string | null) => number
  onPick: (pick: string | null) => void
}

/** Which app role the human is reviewing as. Sits on top of the queue: they
 * sign into the app once as that role and work through its checks. */
export function RolePicker({ roles, pick, count, onPick }: Props) {
  if (!roles.length) return null
  const chip = (value: string | null, label: string, undeclared = false) => (
    <button
      key={value === null ? '' : `r:${value}`}
      type="button"
      className={'role-chip' + (pick === value ? ' role-chip--on' : '')
        + (undeclared ? ' role-chip--undeclared' : '')}
      aria-pressed={pick === value}
      title={undeclared ? 'undeclared role' : undefined}
      onClick={() => onPick(value)}
    >
      {label} <span className="role-chip-count">{count(value)}</span>
    </button>
  )
  return (
    <div className="role-picker" role="group" aria-label="Review as role">
      {chip(null, 'All')}
      {roles.map(r => chip(r.name, r.name, r.undeclared))}
    </div>
  )
}
