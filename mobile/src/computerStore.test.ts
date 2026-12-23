import { ComputerStore, StateStore } from './computerStore';
import { loadServers, saveServers, type Server } from './servers';
import { mergeComputer, type Computer, type RepoRow } from './computers';

const mockEntries: Record<string, string> = {};
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (k: string) => mockEntries[k] ?? null),
  setItemAsync: jest.fn(async (k: string, v: string) => { mockEntries[k] = v; }),
  deleteItemAsync: jest.fn(async (k: string) => { delete mockEntries[k]; }),
}));

const conn = { host: 'my-box.example.ts.net', port: 7307, token: 't'.repeat(43), secure: true, device: 'd'.repeat(43) };
const row = (over: Partial<RepoRow> = {}): RepoRow => ({
  slug: 'my-app', server_id: 'aaaa', name: 'My app', state: 'running', port: 7317, secure: true, remote: true, host: null,
  to_check: null, failed: null, hooks: 'ok', outdated: false, log: [], ...over,
});
const computer = (over: Partial<Computer> = {}): Computer => ({
  id: 'abcdef0123456789', name: 'my-box', conn, repos: [row()], seenAt: 1000, old: [], buzzes: [], ...over,
});
const many = (n: number) => Array.from({ length: n }, (_, i) => row({ slug: `repo-${i}`, server_id: `id${i}`, name: 'é'.repeat(60) }));
const secrets = (n: number) => Array.from({ length: n }, (_, i) => ({ serverId: `id${i}`, secret: `${i}`.padStart(43, 's'), host: conn.host }));

/** A store that dies at its `at`th write or delete, as an app closed halfway does. */
function breaking(entries: Map<string, string>, at = Infinity) {
  let n = 0;
  const step = () => { n += 1; if (n >= at) throw new Error('closed'); };
  return {
    steps: () => n,
    secure: {
      get: async (k: string) => entries.get(k) ?? null,
      set: async (k: string, v: string) => { step(); entries.set(k, v); },
      del: async (k: string) => { step(); entries.delete(k); },
    },
  };
}
const read = (entries: Map<string, string>) => new ComputerStore(breaking(entries).secure).load();
const text = (entries: Map<string, string>) => [...entries.values()].join('\n');

beforeEach(() => { for (const k of Object.keys(mockEntries)) delete mockEntries[k]; });

describe('ComputerStore', () => {
  it('round-trips 50 repos and their old secrets, in entries of at most 2 KB', async () => {
    const entries = new Map<string, string>();
    const c = computer({ repos: many(50), old: secrets(50), buzzes: many(50).map((r) => r.server_id!) });
    await new ComputerStore(breaking(entries).secure).save([c]);
    expect(await read(entries)).toEqual([c]);
    for (const [k, v] of entries) {
      expect(Buffer.byteLength(v, 'utf8')).toBeLessThanOrEqual(2048);
      expect(k).toMatch(/^[A-Za-z0-9._-]+$/);
    }
  });
  it('stores neither the log nor the counts, and never the pairing code', async () => {
    const entries = new Map<string, string>();
    await new ComputerStore(breaking(entries).secure).save([computer({
      conn: { ...conn, pair: 'one-time' }, repos: [row({ log: ['private line'], to_check: 424242 })],
    })]);
    expect(text(entries)).not.toMatch(/private line|424242|one-time/);
    expect((await read(entries))[0].repos).toEqual([row()]);
  });
  it('a write that ends anywhere leaves the old state or the new one', async () => {
    const before = computer({ repos: many(30), old: secrets(30) });
    const after = computer({ repos: many(12).map((r) => ({ ...r, state: 'stopped' as const })), old: secrets(3), conn: { ...conn, token: 'new' } });
    const base = new Map<string, string>();
    await new ComputerStore(breaking(base).secure).save([before]);
    for (let at = 1, done = false; !done; at += 1) {
      const entries = new Map(base);
      const broken = breaking(entries, at);
      const store = new ComputerStore(broken.secure);
      await store.load();
      await store.save([after]).catch(() => {});
      done = broken.steps() < at;
      const found = await read(entries);
      expect([[before], [after]]).toContainEqual(found);
      if (done) expect(found).toEqual([after]);
    }
  });
  it('old secrets that are done with are gone from the phone, also after a failed clean-up', async () => {
    const entries = new Map<string, string>();
    const store = new ComputerStore(breaking(entries).secure);
    await store.save([computer({ old: secrets(30) })]);
    const left = new Map(entries);
    await store.save([computer()]);
    expect(text(entries)).not.toContain(secrets(1)[0].secret);
    // The same with every delete failing, then the next launch.
    const stuck = new ComputerStore({ ...breaking(left).secure, del: async () => { throw new Error('no'); } });
    await stuck.load();
    await stuck.save([computer()]);
    expect(text(left)).toContain(secrets(1)[0].secret);
    await read(left);
    expect(text(left)).not.toContain(secrets(1)[0].secret);
  });
  it('one damaged entry loses only itself', async () => {
    const entries = new Map<string, string>();
    const other = computer({ id: 'other', name: 'other' });
    await new ComputerStore(breaking(entries).secure).save([computer({ repos: many(50) }), other]);
    const part = new Map(entries);
    const piece = [...part.keys()].find((k) => /r1$/.test(k))!;
    part.set(piece, '{oops');
    const found = await read(part);
    expect(found).toHaveLength(2);
    expect(found[0].repos.length).toBeGreaterThan(20);
    expect(found[0].repos.length).toBeLessThan(50);
    entries.set('eyeball.computer.0', '{oops');
    expect(await read(entries)).toEqual([other]);
  });
  it('repairs a damaged entry with the next save', async () => {
    const entries = new Map<string, string>();
    await new ComputerStore(breaking(entries).secure).save([computer()]);
    entries.set([...entries.keys()].find((k) => /r0$/.test(k))!, '{oops');
    const store = new ComputerStore(breaking(entries).secure);
    await store.load();
    await store.save([computer()]);
    expect(await read(entries)).toEqual([computer()]);
  });
  it('an entry that cannot be read now is not written over', async () => {
    const entries = new Map<string, string>();
    await new ComputerStore(breaking(entries).secure).save([computer()]);
    const shut = breaking(entries).secure;
    const store = new ComputerStore({ ...shut, get: async (k) => { if (k === 'eyeball.computer.0') throw new Error('locked'); return shut.get(k); } });
    expect(await store.load()).toEqual([]);
    await store.save([computer({ id: 'other' })]);
    expect((await read(entries)).map((c) => c.id)).toEqual(['abcdef0123456789', 'other']);
  });
  it('a removed computer leaves nothing', async () => {
    const entries = new Map<string, string>();
    const store = new ComputerStore(breaking(entries).secure);
    await store.save([computer({ repos: many(50), old: secrets(50) })]);
    await store.save([]);
    expect(entries.size).toBe(0);
  });
  it('a full phone can still store a computer under its new id, and a cut leaves the old or the new', async () => {
    const at = (n: number) => ({ ...conn, port: 7000 + n });
    const others = Array.from({ length: 15 }, (_, i) => computer({ id: `m${i}`, conn: at(i) }));
    const waiting = computer({ id: 'waiting.h.7307', repos: [] });
    const real = computer({ repos: many(12), old: secrets(3) });
    const base = new Map<string, string>();
    await new ComputerStore(breaking(base).secure).save([...others, waiting]);
    for (let cut = 1, done = false; !done; cut += 1) {
      const entries = new Map(base);
      const broken = breaking(entries, cut);
      const store = new ComputerStore(broken.secure);
      await store.load();
      const saved = await store.save([...others, real]).then(() => true, () => false);
      done = broken.steps() < cut;
      const found = await read(entries);
      expect(found.slice(0, 15)).toEqual(others);
      expect([[waiting], [real]]).toContainEqual(found.slice(15));
      if (done) expect([saved, found[15]]).toEqual([true, real]);
    }
  });
  it('a write that fails while deletes work costs neither the old computer nor its old secrets', async () => {
    const entries = new Map<string, string>();
    const io = breaking(entries).secure;
    const old = computer({ repos: many(3), old: secrets(3) });
    let full = false;
    const store = new ComputerStore({ ...io, set: async (k, v) => { if (full) throw new Error('full'); await io.set(k, v); } });
    await store.save([old]);
    full = true;
    await expect(store.save([computer({ id: 'fresh', conn: { ...conn, host: 'other.example' } })])).rejects.toThrow('full');
    expect(await read(entries)).toEqual([old]);
    // Once there is room again, the same store settles it.
    full = false;
    const fresh = computer({ id: 'fresh', conn: { ...conn, host: 'other.example' } });
    await store.save([fresh]);
    expect(await read(entries)).toEqual([fresh]);
  });
  it('a computer added again after its removal failed halfway is stored whole', async () => {
    const entries = new Map<string, string>();
    const io = breaking(entries).secure;
    let stuck = true;
    const store = new ComputerStore({ ...io, del: async (k) => { if (stuck && k === 'eyeball.computer.0') throw new Error('no'); await io.del(k); } });
    await store.save([computer()]);
    await expect(store.save([])).rejects.toThrow('no');
    stuck = false;
    await store.save([computer()]);
    expect(await read(entries)).toEqual([computer()]);
  });
  it('writes only what changed', async () => {
    const io = breaking(new Map());
    const store = new ComputerStore(io.secure);
    await store.save([computer({ repos: many(50) })]);
    const before = io.steps();
    await store.save([computer({ repos: many(50) })]);
    expect(io.steps()).toBe(before);
    await store.save([computer({ repos: many(50), seenAt: 61_000 })]);
    expect(io.steps()).toBe(before + 1);
  });
});

describe('StateStore', () => {
  const single: Server = { id: 'aaaa', project: 'My app', conn: { host: conn.host, port: 7317, token: 'old', secure: true, device: 'old-secret' } };
  it('reads what app 1.0.0 wrote', async () => {
    mockEntries['eyeball.connections'] = JSON.stringify([single]);
    expect(await new StateStore().load()).toEqual({ singles: [single], computers: [] });
  });
  it('a move that is cut short never loses the repo, and is completed by doing it again', async () => {
    const SecureStore = jest.requireMock('expo-secure-store') as { setItemAsync: jest.Mock; deleteItemAsync: jest.Mock };
    const normal = SecureStore.setItemAsync.getMockImplementation()!;
    const before = { singles: [single], computers: [] };
    const after = mergeComputer(before, computer());
    expect(after.singles).toEqual([]);
    for (let at = 1; at <= 5; at += 1) {
      for (const k of Object.keys(mockEntries)) delete mockEntries[k];
      await saveServers([single]);
      const store = new StateStore();
      await store.load();
      let n = 0;
      SecureStore.setItemAsync.mockImplementation(async (k: string, v: string) => { n += 1; if (n >= at) throw new Error('closed'); return normal(k, v); });
      const saved = await store.save(after).then(() => true, () => false);
      SecureStore.setItemAsync.mockImplementation(normal);
      const found = await new StateStore().load();
      expect(found.singles.length + found.computers.length).toBeGreaterThan(0);
      if (saved) expect(found).toEqual(after);
      else {
        expect(found.singles).toEqual([single]);
        // The same store tries again with its next save.
        await store.save(after);
        expect(await new StateStore().load()).toEqual(after);
      }
    }
  });
  it('writes the single repos only when they changed', async () => {
    await saveServers([single]);
    const store = new StateStore();
    const state = await store.load();
    mockEntries['eyeball.connections'] = 'untouched';
    await store.save({ ...state, computers: [computer()] });
    expect(mockEntries['eyeball.connections']).toBe('untouched');
    await store.save({ singles: [], computers: [computer()] });
    expect(await loadServers()).toEqual([]);
  });
});
