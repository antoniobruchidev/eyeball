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

/** What '+ Add a key' appends to: the add-row drafts already in progress,
 * or — if none exist yet — the rows currently on screen, which on an
 * empty file is the one implicit blank row. Appending to `added` alone
 * made '+' a no-op on an empty file: `added` starts at `[]`, so the first
 * click produced a one-item array — the same single row already shown. */
export function withAddedRow(added: NewRow[], shown: NewRow[]): NewRow[] {
  return [...(added.length ? added : shown), { key: '', value: '' }]
}
