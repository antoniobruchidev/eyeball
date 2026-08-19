/** Has someone actually typed something into the base-URL field?
 *
 * Two callers, one rule, and both exist because of the same bug. `onBlur`
 * fires on focus loss whether or not anyone typed, so a stale tab used to
 * PUT its old value merely because someone clicked into the field and out
 * again — silently overwriting a newer value with one nobody had entered.
 * Writing only what was actually changed is what stops that.
 *
 * The other caller is the refresh a tab runs when it regains focus. Nothing
 * pushes config changes — the SSE stream deliberately carries only tasks and
 * services — so a tab left open goes stale and re-reads on focus. That
 * refresh must yield to an edit in progress rather than replacing what
 * someone is halfway through typing, which is the same question asked from
 * the other side. */
export function isEdited(current: string, saved: string): boolean {
  return current !== saved
}
