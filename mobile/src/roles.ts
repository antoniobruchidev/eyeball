import type { Connection } from './types';

/** One remembered pick per server. SecureStore keys allow only
 * alphanumerics, `.`, `-` and `_`, hence a hash rather than the host.
 * Kept for the migration of prefs saved before servers had an id. */
export function pickKey(conn: Connection): string {
  let h = 5381;
  for (const ch of `${conn.host}:${conn.port}`) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0;
  return `eyeball.rolePick.${h.toString(16)}`;
}
