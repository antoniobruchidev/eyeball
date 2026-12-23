import { decodeBase64 } from './base64';
import { plainHost } from './computers';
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

/** The JSON value a link carries as base64url; undefined when it is none. */
function packed(value: string): unknown {
  if (!/^[A-Za-z0-9_-]+$/.test(value)) return undefined;
  try {
    const std = value.replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(utf8(decodeBase64(std + '='.repeat((4 - (std.length % 4)) % 4))));
  } catch {
    return undefined;
  }
}

/** What a cookie or a header can carry. */
const plainSecret = (s: unknown): s is string => typeof s === 'string' && /^[\x21-\x7e]{1,200}$/.test(s) && !/[;,]/.test(s);

/** The repo manager an `eyeball://connect?host=H&manager=<base64url JSON>` link leads to, or null when it is
 * malformed. The link names no repos: the manager tells them. Its `pair` code is never saved. */
export function parseComputerLink(params: Params): Connection | null {
  const { host, manager } = params;
  if (typeof host !== 'string' || !plainHost(host) || typeof manager !== 'string') return null;
  const { port, secure, token, pair } = (packed(manager) ?? {}) as Record<string, unknown>;
  if (typeof port !== 'number' || !Number.isInteger(port) || port < 1 || port > 65535) return null;
  if (typeof secure !== 'boolean' || !plainSecret(token)) return null;
  if (pair !== undefined && !plainSecret(pair)) return null;
  return { host, port, token, secure, ...(pair ? { pair } : {}) };
}

/** The repos an `eyeball://connect?host=H&all=<base64url JSON list>` link carries, all on one host, or null
 * when nothing usable is in it. Each entry goes through `parseConnectLink`, so a bad one is dropped alone. */
export function parsePairAllLink(params: Params): { host: string; entries: (Connection & { repo: string })[] } | null {
  const { host, all } = params;
  if (typeof host !== 'string' || typeof all !== 'string') return null;
  const list = packed(all);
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
