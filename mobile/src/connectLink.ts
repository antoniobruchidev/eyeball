import { DEFAULT_PORT, parseConnection } from './connection';
import type { Connection } from './types';

type Params = Record<string, string | string[] | undefined>;

/** The connection an `eyeball://connect?...` link carries, or null when it is partial or malformed.
 * A `pair` code (the dashboard's one-time approval) rides along as `conn.pair`; it is never saved. */
export function parseConnectLink(params: Params): Connection | null {
  const { host, port, secure, token, pair } = params;
  if (typeof host !== 'string' || typeof token !== 'string') return null;
  if (port !== undefined && typeof port !== 'string') return null;
  if (secure !== undefined && secure !== '0' && secure !== '1') return null;
  const parsed = parseConnection({ host, port: port ?? String(DEFAULT_PORT), token });
  if (!parsed.ok) return null;
  // The link says which scheme; a scheme typed into the host does not override it.
  const conn = secure === undefined ? parsed.conn : { ...parsed.conn, secure: secure === '1' };
  return typeof pair === 'string' && pair ? { ...conn, pair } : conn;
}
