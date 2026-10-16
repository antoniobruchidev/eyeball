import * as SecureStore from 'expo-secure-store';
import {
  loadServers, saveServers, upsertServer, removeServer, adoptIdentity,
  prefKey, migratePrefs, forgetPrefs,
} from './servers';
import { pickKey } from './roles';

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    __store: store,
    getItemAsync: jest.fn(async (k: string) => store[k] ?? null),
    setItemAsync: jest.fn(async (k: string, v: string) => { store[k] = v; }),
    deleteItemAsync: jest.fn(async (k: string) => { delete store[k]; }),
  };
});

const store = (SecureStore as unknown as { __store: Record<string, string> }).__store;
const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const ID_A = 'aaaaaaaaaaaaaaaa';
const ID_B = 'bbbbbbbbbbbbbbbb';

beforeEach(() => {
  for (const k of Object.keys(store)) delete store[k];
});

describe('loadServers', () => {
  it('turns the legacy single connection into a one-entry list and deletes the legacy key', async () => {
    store['eyeball.connection'] = JSON.stringify(conn);
    expect(await loadServers()).toEqual([{ id: null, project: null, conn }]);
    expect(store['eyeball.connection']).toBeUndefined();
    expect(JSON.parse(store['eyeball.connections'])).toEqual([{ id: null, project: null, conn }]);
  });
  it('returns an empty list when nothing is stored', async () => {
    expect(await loadServers()).toEqual([]);
  });
  it('drops malformed entries', async () => {
    store['eyeball.connections'] = JSON.stringify([
      { id: ID_A, project: 'p', conn },
      { id: ID_B, project: 'q', conn: { host: 1 } },
      'junk',
    ]);
    expect(await loadServers()).toEqual([{ id: ID_A, project: 'p', conn }]);
  });
  it('round-trips through saveServers', async () => {
    const list = [{ id: ID_A, project: 'p', conn }];
    await saveServers(list);
    expect(await loadServers()).toEqual(list);
  });
});

describe('list edits', () => {
  it('upsertServer with an existing id replaces host and token in place', () => {
    const list = [
      { id: ID_A, project: 'p', conn },
      { id: ID_B, project: 'q', conn },
    ];
    const next = upsertServer(list, { id: ID_A, project: 'p2', conn: { ...conn, host: '10.0.0.9', token: 'new' } });
    expect(next).toHaveLength(2);
    expect(next[0].conn.host).toBe('10.0.0.9');
    expect(next[0].conn.token).toBe('new');
    expect(next[0].project).toBe('p2');
    expect(next[1].id).toBe(ID_B);
  });
  it('upsertServer appends an unknown id', () => {
    const next = upsertServer([{ id: ID_A, project: 'p', conn }], { id: ID_B, project: 'q', conn });
    expect(next.map((s) => s.id)).toEqual([ID_A, ID_B]);
  });
  it('removeServer drops by id', () => {
    const next = removeServer([{ id: ID_A, project: 'p', conn }, { id: ID_B, project: 'q', conn }], ID_A);
    expect(next.map((s) => s.id)).toEqual([ID_B]);
  });
  it('adoptIdentity fills a migrated entry', () => {
    const next = adoptIdentity([{ id: null, project: null, conn }], conn, ID_A, 'proj');
    expect(next).toEqual([{ id: ID_A, project: 'proj', conn }]);
  });
  it('adoptIdentity merges a migrated entry into an existing one with that id', () => {
    const fresh = { ...conn, host: '10.0.0.7', token: 'fresh' };
    const next = adoptIdentity(
      [{ id: ID_A, project: 'old', conn }, { id: null, project: null, conn: fresh }],
      fresh, ID_A, 'proj',
    );
    expect(next).toHaveLength(1);
    expect(next[0]).toEqual({ id: ID_A, project: 'proj', conn: fresh });
  });
});

describe('per-server preferences', () => {
  it('prefKey namespaces by server id', () => {
    expect(prefKey(ID_A)).toBe(`eyeball.server.${ID_A}`);
  });
  it('migratePrefs moves the three values and deletes the old keys', async () => {
    const old = pickKey(conn);
    store[old] = 'qa';
    store[`${old}.tier`] = 'paid';
    store[`${old}.speaker`] = 'off';
    await migratePrefs(conn, ID_A);
    expect(store[`${prefKey(ID_A)}.rolePick`]).toBe('qa');
    expect(store[`${prefKey(ID_A)}.tier`]).toBe('paid');
    expect(store[`${prefKey(ID_A)}.speaker`]).toBe('off');
    expect(store[old]).toBeUndefined();
    expect(store[`${old}.tier`]).toBeUndefined();
    expect(store[`${old}.speaker`]).toBeUndefined();
  });
  it('migratePrefs copies only keys that exist', async () => {
    store[pickKey(conn)] = 'qa';
    await migratePrefs(conn, ID_A);
    expect(store[`${prefKey(ID_A)}.rolePick`]).toBe('qa');
    expect(`${prefKey(ID_A)}.tier` in store).toBe(false);
    expect(`${prefKey(ID_A)}.speaker` in store).toBe(false);
  });
  it('forgetPrefs deletes the three new keys', async () => {
    for (const s of ['rolePick', 'tier', 'speaker']) store[`${prefKey(ID_A)}.${s}`] = 'x';
    await forgetPrefs(ID_A);
    expect(Object.keys(store)).toEqual([]);
  });
});
