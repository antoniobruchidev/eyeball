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
