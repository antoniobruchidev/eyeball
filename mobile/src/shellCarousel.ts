/** The session one step from `current`, clamped at both ends (the "+" page after the last is the screen's).
 * With nothing current, or the current one gone, the first; with no sessions, null. */
export function nextIndex(ids: string[], current: string | null, step: 1 | -1): string | null {
  if (ids.length === 0) return null;
  const at = current === null ? -1 : ids.indexOf(current);
  if (at < 0) return ids[0];
  return ids[Math.min(ids.length - 1, Math.max(0, at + step))];
}

/** The current session while it is still listed; else the first; with no sessions, null. */
export function keepCurrent(ids: string[], current: string | null): string | null {
  if (current !== null && ids.includes(current)) return current;
  return ids[0] ?? null;
}
