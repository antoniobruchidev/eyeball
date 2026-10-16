import * as SecureStore from 'expo-secure-store';
import { LEGACY_KEY, validConnection } from './connection';
import { pickKey } from './roles';
import type { Connection } from './types';

/** id/project are null until the first /api/config of a migrated entry. */
export interface Server { id: string | null; project: string | null; conn: Connection }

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

export function upsertServer(list: Server[], s: Server & { id: string }): Server[] {
  return list.some((e) => e.id === s.id)
    ? list.map((e) => (e.id === s.id ? { id: s.id, project: s.project, conn: s.conn } : e))
    : [...list, s];
}

export function removeServer(list: Server[], id: string): Server[] {
  return list.filter((e) => e.id !== id);
}

/** Fills the migrated (id-less) entry for `conn`; if another entry already
 * has that id, the two become one, keeping the fresher connection. */
export function adoptIdentity(list: Server[], conn: Connection, id: string, project: string): Server[] {
  const idx = list.findIndex((e) => e.id === null && e.conn.host === conn.host && e.conn.port === conn.port);
  if (idx < 0) return list;
  const existing = list.findIndex((e) => e.id === id);
  if (existing < 0) return list.map((e, i) => (i === idx ? { id, project, conn: list[idx].conn } : e));
  return list
    .map((e, i) => (i === existing ? { id, project, conn: list[idx].conn } : e))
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
