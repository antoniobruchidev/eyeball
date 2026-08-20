/** Pure selection-set helpers for the queue's screening checkboxes.
 *
 * All return fresh Sets: React state must never be mutated in place, and
 * a Set is state here. `prune` exists because the queue refreshes under
 * the selection — a task verdicted elsewhere, or knocked back by an agent,
 * leaves pending, and a selection that kept its id would dispatch a batch
 * the server rejects with a 400 naming an id the human can no longer see. */

export function toggle(sel: ReadonlySet<number>, id: number): Set<number> {
  const next = new Set(sel)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  return next
}

export function withAll(
  sel: ReadonlySet<number>, ids: number[], on: boolean,
): Set<number> {
  const next = new Set(sel)
  for (const id of ids) {
    if (on) next.add(id)
    else next.delete(id)
  }
  return next
}

export function prune(
  sel: ReadonlySet<number>, validIds: number[],
): Set<number> {
  const valid = new Set(validIds)
  return new Set([...sel].filter(id => valid.has(id)))
}

export function allSelected(
  sel: ReadonlySet<number>, ids: number[],
): boolean {
  return ids.length > 0 && ids.every(id => sel.has(id))
}
