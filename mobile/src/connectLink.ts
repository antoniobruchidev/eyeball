import { decodeBase64 } from './base64';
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

/** UTF-8 bytes to a string; percent-decoding is the one decoder every JS runtime has. */
function utf8(bytes: Uint8Array): string {
  let pct = '';
  for (const b of bytes) pct += '%' + b.toString(16).padStart(2, '0');
  return decodeURIComponent(pct);
}

/** The repos an `eyeball://connect?host=H&all=<base64url JSON list>` link carries, all on one host, or null
 * when nothing usable is in it. Each entry goes through `parseConnectLink`, so a bad one is dropped alone. */
export function parsePairAllLink(params: Params): { host: string; entries: (Connection & { repo: string })[] } | null {
  const { host, all } = params;
  if (typeof host !== 'string' || typeof all !== 'string' || !/^[A-Za-z0-9_-]+$/.test(all)) return null;
  let list: unknown;
  try {
    const std = all.replace(/-/g, '+').replace(/_/g, '/');
    list = JSON.parse(utf8(decodeBase64(std + '='.repeat((4 - (std.length % 4)) % 4))));
  } catch {
    return null;
  }
  if (!Array.isArray(list)) return null;
  const entries: (Connection & { repo: string })[] = [];
  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    const { repo, port, secure, token, pair } = item as Record<string, unknown>;
    if (typeof repo !== 'string' || typeof port !== 'number' || typeof secure !== 'boolean') continue;
    const conn = parseConnectLink({
      host, port: String(port), secure: secure ? '1' : '0',
      token: typeof token === 'string' ? token : undefined,
      pair: typeof pair === 'string' ? pair : undefined,
    });
    if (conn) entries.push({ ...conn, repo });
  }
  return entries.length > 0 ? { host, entries } : null;
}
