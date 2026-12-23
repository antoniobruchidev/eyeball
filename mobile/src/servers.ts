import * as SecureStore from 'expo-secure-store';
import { LEGACY_KEY, validConnection } from './connection';
import { pickKey } from './roles';
import type { RepoState } from './computers';
import type { Connection } from './types';

/** id/project are null until the first /api/config of a migrated entry. All but `key` of the rest is only there for a
 * repo of a computer: see `listServers`, which makes those. */
export interface Server {
  id: string | null;
  project: string | null;
  conn: Connection;
  /** What it goes by when its id is another entry's key; stored with a single repo, so that it never takes that key later. */
  key?: string;
  /** The computer's id, and the repo's name in its manager's routes. */
  computer?: string;
  slug?: string;
  state?: RepoState;
  /** Not to be contacted now: it does not run, or its computer has not let this phone in. */
  off?: true;
}

const LIST_KEY = 'eyeball.connections';

function readList(raw: string): Server[] {
  const parsed = JSON.parse(raw);
  if (!Array.isArray(parsed)) return [];
  const out: Server[] = [];
  for (const e of parsed) {
    const conn = validConnection(e?.conn);
    if (!conn) continue;
    out.push({
      id: typeof e.id === 'string' ? e.id : null,
      project: typeof e.project === 'string' ? e.project : null,
      conn,
      ...(typeof e.id === 'string' && typeof e.key === 'string' ? { key: e.key } : {}),
    });
  }
  return out;
}

export async function saveServers(list: Server[]): Promise<void> {
  await SecureStore.setItemAsync(LIST_KEY, JSON.stringify(list));
}

export async function loadServers(): Promise<Server[]> {
  try {
    const raw = await SecureStore.getItemAsync(LIST_KEY);
    if (raw) return readList(raw);
    const legacy = await SecureStore.getItemAsync(LEGACY_KEY);
    if (!legacy) return [];
    const conn = validConnection(JSON.parse(legacy));
    if (!conn) return [];
    const list: Server[] = [{ id: null, project: null, conn }];
    await saveServers(list);
    await SecureStore.deleteItemAsync(LEGACY_KEY);
    return list;
  } catch {
    return [];
  }
}

/** A tab's identity: the server id, or host:port while a migrated entry has none. A computer's repo may have
 * another, as two entries can have one id. */
export function serverKey(s: Server): string {
  return s.key ?? s.id ?? `${s.conn.host}:${s.conn.port}`;
}

export function sameAddress(a: Connection, b: Connection): boolean {
  return a.host === b.host && a.port === b.port;
}

/** Adds or updates the entry with `s.id`. An id-less entry at the same
 * address is the same server under its migrated name: it is replaced. `key` when it can't go by its id. */
export function upsertServer(list: Server[], s: Server & { id: string }, key?: string): Server[] {
  const entry = { id: s.id, project: s.project, conn: s.conn, ...(key === undefined ? {} : { key }) };
  const stale = (e: Server) => e.id === null && sameAddress(e.conn, s.conn);
  if (list.some((e) => e.id === s.id)) {
    return list.filter((e) => !stale(e)).map((e) => (e.id === s.id ? entry : e));
  }
  const idx = list.findIndex(stale);
  if (idx < 0) return [...list, entry];
  return list.map((e, i) => (i === idx ? entry : e)).filter((e, i) => i === idx || !stale(e));
}

/** A server that has not approved this phone yet cannot say who it is, so it is kept as an id-less entry
 * (a host:port tab) until it does. An entry already at that address keeps its identity and takes the fresh connection. */
export function upsertPending(list: Server[], conn: Connection): Server[] {
  if (list.some((e) => sameAddress(e.conn, conn))) {
    return list.map((e) => (sameAddress(e.conn, conn) ? { ...e, conn } : e));
  }
  return [...list, { id: null, project: null, conn }];
}

/** Saves a device secret a response carried into the entry it belongs to (the same connection, or failing that the
 * same address); null when there is nothing to save. A response to a request sent with a stale device (or none)
 * loses to a secret already saved, so parallel requests that each minted one keep only the first. */
export function saveDevice(list: Server[], conn: Connection, secret: string): Server[] | null {
  const entry = list.find((s) => s.conn === conn) ?? list.find((s) => sameAddress(s.conn, conn));
  if (!entry || entry.conn.device === secret) return null;
  if (entry.conn.device !== undefined && entry.conn.device !== conn.device) return null;
  return list.map((s) => (s === entry ? { ...s, conn: { ...s.conn, device: secret } } : s));
}

/** Moves the entry at `conn`'s address to https, once that address was found answering only there. */
export function saveSecure(list: Server[], conn: Connection): Server[] | null {
  const entry = list.find((s) => sameAddress(s.conn, conn));
  if (!entry || entry.conn.secure) return null;
  return list.map((s) => (s === entry ? { ...s, conn: { ...s.conn, secure: true } } : s));
}

/** Swaps in a rotated token for the entry holding `conn`; the device secret stays, because the server kept this phone's device through the rotation. */
export function saveToken(list: Server[], conn: Connection, token: string): Server[] | null {
  const entry = list.find((s) => s.conn === conn) ?? list.find((s) => sameAddress(s.conn, conn));
  if (!entry) return null;
  return list.map((s) => (s === entry ? { ...s, conn: { ...s.conn, token } } : s));
}

/** Drops the entry whose `serverKey` is `key`. */
export function removeServer(list: Server[], key: string): Server[] {
  return list.filter((e) => serverKey(e) !== key);
}

/** Fills the migrated (id-less) entry for `conn`; if another entry already
 * has that id, the two become one, keeping that entry's connection: it was
 * added after the migration, so it is the fresher one. `key` when it can't go by its id. */
export function adoptIdentity(list: Server[], conn: Connection, id: string, project: string, key?: string): Server[] {
  const idx = list.findIndex((e) => e.id === null && sameAddress(e.conn, conn));
  if (idx < 0) return list;
  const existing = list.findIndex((e) => e.id === id);
  if (existing < 0) return list.map((e, i) => (i === idx ? { id, project, conn: list[idx].conn, ...(key === undefined ? {} : { key }) } : e));
  return list
    .map((e, i) => (i === existing ? { ...e, project } : e))
    .filter((_, i) => i !== idx);
}

export function prefKey(serverId: string): string {
  return `eyeball.server.${serverId}`;
}

const SUFFIXES: [old: string, next: string][] = [['', '.rolePick'], ['.tier', '.tier'], ['.speaker', '.speaker']];

export async function migratePrefs(conn: Connection, serverId: string): Promise<void> {
  const oldBase = pickKey(conn);
  for (const [o, n] of SUFFIXES) {
    const v = await SecureStore.getItemAsync(oldBase + o);
    if (v === null) continue;
    await SecureStore.setItemAsync(prefKey(serverId) + n, v);
    await SecureStore.deleteItemAsync(oldBase + o);
  }
}

export async function forgetPrefs(serverId: string): Promise<void> {
  for (const [, n] of SUFFIXES) await SecureStore.deleteItemAsync(prefKey(serverId) + n);
}
