import { routeChips } from '../lib/groups'
import type { Task } from '../types'

interface Props {
  /** Every live check, unfiltered, so a chip never vanishes by being on. */
  tasks: Task[]
  on: Set<string>
  onChange: (next: Set<string>) => void
}

/** One chip per route, plus Previews; clicking narrows every group to those
 * routes. `All` clears. Hidden while there is nothing to choose between. */
export function RouteChips({ tasks, on, onChange }: Props) {
  const chips = routeChips(tasks)
  if (chips.length < 2) return null
  const toggle = (key: string) => {
    const next = new Set(on)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    onChange(next)
  }
  return (
    <div className="route-chips" role="group" aria-label="filter by route">
      <button className={'role-chip' + (on.size === 0 ? ' role-chip--on' : '')}
        aria-pressed={on.size === 0} onClick={() => onChange(new Set())}>
        All
      </button>
      {chips.map(chip => (
        <button key={chip.key} aria-pressed={on.has(chip.key)}
          className={'role-chip route-chip' + (on.has(chip.key) ? ' role-chip--on' : '')}
          title={chip.label} onClick={() => toggle(chip.key)}>
          {chip.label}
          {chip.pending > 0 && <span className="role-chip-count"> {chip.pending}</span>}
        </button>
      ))}
    </div>
  )
}
