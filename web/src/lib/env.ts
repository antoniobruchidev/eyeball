/** The same rule the server enforces, so the modal can refuse first.
 *
 * Duplicated deliberately rather than fetched: a key is written into a line
 * of a file, and the server must reject a bad one whatever the client
 * believes. This copy only saves a round trip. */
export const ENV_KEY_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

export function isUsableKey(key: string): boolean {
  return ENV_KEY_RE.test(key)
}

/** What a hidden value looks like.
 *
 * Fixed width on purpose: a mask that followed the value's length would
 * leak how long the secret is, and a screenshot cannot un-leak it. */
export function masked(_value: string): string {
  return '••••••••'
}

export type NewRow = { key: string; value: string }

/** Identifies one row across renders: the line it occupied when the state
 * was created, and the key it held then. `line` alone is not enough — the
 * server keys rows on line because two entries can share a key, but a
 * concurrent external edit (surfaced by a 409's refetch) can insert or
 * remove a line above this one, so the same line number can end up
 * pointing at a different entry entirely. */
export type RowRef = { line: number; key: string } | null

/** `ref` if the entry it names is still at that line under that key,
 * otherwise `null`.
 *
 * Used to gate `editing`/`revealed`/`confirming` state after `entries`
 * changes out from under the modal: without this check, a save, reveal or
 * delete meant for one entry could silently re-attach to whatever entry
 * now sits at the same line number — writing a human's typed draft into
 * the wrong key, revealing a secret nobody asked to see, or mislabelling
 * the delete-confirm button. */
export function stillCurrent(
  ref: RowRef,
  entries: { key: string; line: number }[],
): RowRef {
  if (!ref) return null
  const entry = entries.find(e => e.line === ref.line)
  return entry && entry.key === ref.key ? ref : null
}

/** What '+ Add a key' appends to: the add-row drafts already in progress,
 * or — if none exist yet — the rows currently on screen, which on an
 * empty file is the one implicit blank row. Appending to `added` alone
 * made '+' a no-op on an empty file: `added` starts at `[]`, so the first
 * click produced a one-item array — the same single row already shown. */
export function withAddedRow(added: NewRow[], shown: NewRow[]): NewRow[] {
  return [...(added.length ? added : shown), { key: '', value: '' }]
}
