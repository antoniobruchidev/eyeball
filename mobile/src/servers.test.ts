import * as SecureStore from 'expo-secure-store';
import {
  loadServers, saveServers, upsertServer, removeServer, adoptIdentity,
  prefKey, migratePrefs, forgetPrefs, serverKey, upsertPending, saveDevice, saveSecure,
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
  it('a stored device survives a load; a non-string one is dropped', async () => {
    store['eyeball.connections'] = JSON.stringify([
      { id: ID_A, project: 'p', conn: { ...conn, device: 'sek' } },
      { id: ID_B, project: 'q', conn: { ...conn, device: 7, pair: 'leak' } },
    ]);
    expect(await loadServers()).toEqual([
      { id: ID_A, project: 'p', conn: { ...conn, device: 'sek' } },
      { id: ID_B, project: 'q', conn },
    ]);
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
  it('adoptIdentity merges a migrated entry into an existing one with that id, keeping the newer connection', () => {
    // The entry with an id was added after the migration, so its connection is the fresher one.
    const legacy = { ...conn, host: '10.0.0.7', token: 'old' };
    const next = adoptIdentity(
      [{ id: ID_A, project: 'old', conn }, { id: null, project: null, conn: legacy }],
      legacy, ID_A, 'proj',
    );
    expect(next).toHaveLength(1);
    expect(next[0]).toEqual({ id: ID_A, project: 'proj', conn });
  });
  it('upsertServer replaces the id-less entry at the same host and port, with the new connection', () => {
    const legacy = { ...conn, token: 'rotated-away' };
    const other = { ...conn, host: '10.0.0.3' };
    const next = upsertServer(
      [{ id: null, project: null, conn: legacy }, { id: ID_B, project: 'q', conn: other }],
      { id: ID_A, project: 'p', conn: { ...conn, token: 'new' } },
    );
    expect(next).toEqual([
      { id: ID_A, project: 'p', conn: { ...conn, token: 'new' } },
      { id: ID_B, project: 'q', conn: other },
    ]);
  });
  it('upsertServer with a known id also drops an id-less entry at the same host and port', () => {
    const next = upsertServer(
      [{ id: ID_A, project: 'p', conn: { ...conn, host: '10.0.0.9' } }, { id: null, project: null, conn }],
      { id: ID_A, project: 'p', conn },
    );
    expect(next).toEqual([{ id: ID_A, project: 'p', conn }]);
  });
  it('upsertServer leaves an id-less entry at another address alone', () => {
    const other = { ...conn, host: '10.0.0.3' };
    const next = upsertServer([{ id: null, project: null, conn: other }], { id: ID_A, project: 'p', conn });
    expect(next.map((s) => s.id)).toEqual([null, ID_A]);
  });
  it('serverKey is the id, or host:port while the id is unknown', () => {
    expect(serverKey({ id: ID_A, project: 'p', conn })).toBe(ID_A);
    expect(serverKey({ id: null, project: null, conn })).toBe('10.0.0.2:7317');
  });
  it('removeServer drops an id-less entry by its key', () => {
    const next = removeServer([{ id: null, project: null, conn }, { id: ID_B, project: 'q', conn }], '10.0.0.2:7317');
    expect(next.map((s) => s.id)).toEqual([ID_B]);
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

describe('upsertPending', () => {
  it('adds an id-less entry for an unknown address', () => {
    expect(upsertPending([], conn)).toEqual([{ id: null, project: null, conn }]);
  });
  it('refreshes the connection of the entry at the same address, keeping its identity', () => {
    const list = [{ id: ID_A, project: 'p', conn }];
    const next = { ...conn, token: 'new', device: 'd' };
    expect(upsertPending(list, next)).toEqual([{ id: ID_A, project: 'p', conn: next }]);
  });
});

describe('saveDevice', () => {
  const list = [{ id: ID_A, project: 'p', conn }];
  it('saves a minted secret into the entry of that connection', () => {
    expect(saveDevice(list, conn, 's1')).toEqual([{ id: ID_A, project: 'p', conn: { ...conn, device: 's1' } }]);
  });
  it('finds the entry by address when the connection object was replaced', () => {
    expect(saveDevice(list, { ...conn }, 's1')?.[0].conn.device).toBe('s1');
  });
  it('is null for an unknown server or the secret already held', () => {
    expect(saveDevice(list, { ...conn, host: 'other' }, 's1')).toBeNull();
    expect(saveDevice([{ ...list[0], conn: { ...conn, device: 's1' } }], conn, 's1')).toBeNull();
  });
  it('a request sent before the first secret was saved cannot overwrite it', () => {
    const saved = [{ id: ID_A, project: 'p', conn: { ...conn, device: 's1' } }];
    expect(saveDevice(saved, conn, 's2')).toBeNull();
  });
  it('a held secret the server no longer knows is replaced', () => {
    const saved = [{ id: ID_A, project: 'p', conn: { ...conn, device: 's1' } }];
    expect(saveDevice(saved, saved[0].conn, 's2')?.[0].conn.device).toBe('s2');
  });
});

describe('saveSecure', () => {
  const list = [{ id: ID_A, project: 'p', conn }];
  it('moves the entry at that address to https, keeping its device', () => {
    const held = [{ ...list[0], conn: { ...conn, device: 's1' } }];
    expect(saveSecure(held, { ...conn })?.[0].conn).toEqual({ ...conn, device: 's1', secure: true });
  });
  it('is null for an unknown server or one already on https', () => {
    expect(saveSecure(list, { ...conn, host: 'other' })).toBeNull();
    expect(saveSecure([{ ...list[0], conn: { ...conn, secure: true } }], conn)).toBeNull();
  });
});
