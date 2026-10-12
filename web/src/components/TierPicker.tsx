import type { Tier } from '../lib/roles'

interface Props {
  /** null is All. */
  tier: Tier | null
  count: (tier: Tier | null) => number
  onPick: (tier: Tier | null) => void
}

/** Free or paid tier of the app, so a pass can be done on one account. The
 * caller renders it only once some task is paid. */
export function TierPicker({ tier, count, onPick }: Props) {
  const chips: [Tier | null, string][] = [[null, 'All tiers'], ['free', 'Free'], ['paid', 'Paid']]
  return (
    <div className="role-picker" role="group" aria-label="Review tier">
      {chips.map(([value, label]) => (
        <button
          key={label}
          type="button"
          className={'role-chip' + (tier === value ? ' role-chip--on' : '')}
          aria-pressed={tier === value}
          onClick={() => onPick(value)}
        >
          {label} <span className="role-chip-count">{count(value)}</span>
        </button>
      ))}
    </div>
  )
}
