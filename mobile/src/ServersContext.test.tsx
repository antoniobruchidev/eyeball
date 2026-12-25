import * as SecureStore from 'expo-secure-store';
import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { resetDeviceGate } from './api';
import { scanPlan, serverOfBuzz, type RepoRow } from './computers';
import { checkField, readDraft, writeDraft } from './drafts';
import { openComputer } from './managerApi';
import { serverKey } from './servers';
import { ServersProvider, useServers } from './ServersContext';
import type { Connection } from './types';

const mockEntries: Record<string, string> = {};
const mockBroken = { writes: false };
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (k: string) => mockEntries[k] ?? null),
  setItemAsync: jest.fn(async (k: string, v: string) => { if (mockBroken.writes) throw new Error('full'); mockEntries[k] = v; }),
  deleteItemAsync: jest.fn(async (k: string) => { delete mockEntries[k]; }),
}));
jest.mock('./push', () => ({
  getPushToken: jest.fn(async () => 'ExponentPushToken[abc]'),
  knownPushToken: jest.fn(async () => 'ExponentPushToken[abc]'),
  shouldRegister: (role: string) => role === 'owner',
}));

const HOST = 'my-box.example.ts.net';
const M = 'abcdef0123456789';
const PUSH = JSON.stringify({ token: 'ExponentPushToken[abc]' });
const link: Connection = { host: HOST, port: 7307, token: 'owner', secure: true, pair: 'code' };
const repo = (over: Partial<RepoRow> = {}): RepoRow => ({
  slug: 'my-app', server_id: 'aaaa', name: 'My app', state: 'running', port: 7317, secure: true, remote: true, host: null,
  to_check: 0, failed: 0, hooks: 'ok', outdated: false, log: [], ...over,
});

/** The network: one computer that gives a device to whoever asks without one, as the real servers do. */
const net = {
  id: M, repos: [] as RepoRow[], up: true, token: 'owner', letIn: true, minted: 0, known: new Set<string>(),
  inbox: [] as { id: string }[], dismisses: true,
  calls: [] as { at: string; method: string; cookie: string; body?: string }[],
};
const answer = (status: number, body: unknown, device?: string) => {
  const res = {
    ok: status < 300, status, url: 'https://x/api',
    headers: { get: (n: string) => (n === 'x-eyeball-device' ? device ?? null : null) },
    json: async () => body, clone: () => res,
  };
  return res;
};
async function fakeFetch(url: string, init: { method?: string; headers: Record<string, string>; body?: string }) {
  const [, port, path] = /^https?:\/\/[^/]+:(\d+)([^?]*)/.exec(url)!;
  const cookie = init.headers.cookie ?? '';
  net.calls.push({ at: `${port}${path}`, method: init.method ?? 'GET', cookie, body: init.body });
  if (port === '7307' && !net.up) throw new TypeError('network');
  if (url.includes('evil.example:9999')) {
    return path === '/api/config' ? answer(200, { server_id: 'aaaa', project: 'My app', role: 'tester' }) : answer(200, { tasks: [], items: [], unread: 9 });
  }
  const row = net.repos.find((r) => String(r.port) === port);
  if (port !== '7307' && row?.state !== 'running') throw new TypeError('network');
  if (!cookie.includes(`eyeball_remote=${net.token}`) && !cookie.includes('eyeball_remote=old')) return answer(401, null);
  let device = /eyeball_device=([^;]+)/.exec(cookie)?.[1];
  let minted: string | undefined;
  if (!device || !net.known.has(device)) {
    net.minted += 1;
    device = minted = `device-${net.minted}`;
    net.known.add(device);
  }
  if (!net.letIn) return answer(403, { detail: 'device_pending' }, minted);
  const ok = (body: unknown) => answer(200, body, minted);
  if (path === '/api/repos') return ok({ machine: { id: net.id, name: 'my-box', terminal_lock: 'required' }, repos: net.repos });
  if (path === '/api/config') return ok({ server_id: row!.server_id, project: row!.name, role: 'owner' });
  if (path === '/api/tasks') return ok({ tasks: [{ id: 1, title: 'Pay button' }], counts: {} });
  if (path === '/api/inbox') return ok({ items: net.inbox });
  if (path.endsWith('/dismiss') && !net.dismisses) return answer(500, null);
  if (path === '/api/room/unread') return ok({ unread: 0 });
  if (path === '/api/devices') return ok({ devices: [], tokens: {} });
  return ok({});
}

let app: ReturnType<typeof useServers>;
let tree: ReactTestRenderer | null = null;
function Probe() { app = useServers(); return null; }
const settle = () => act(async () => { for (let i = 0; i < 20; i += 1) await new Promise((r) => setImmediate(r)); });
async function start() {
  await act(async () => { tree = create(<ServersProvider><Probe /></ServersProvider>); });
  await settle();
}
async function stop() {
  await act(async () => { tree?.unmount(); });
  tree = null;
}
const refresh = async () => { await act(async () => { await app.refresh(); }); await settle(); };
async function scan() {
  const { conn, list } = await openComputer(link);
  await act(async () => { await app.addComputer(conn, list, scanPlan(app.computers, list.machine.id, conn)); });
  await settle();
}
const asked = (port: number) => net.calls.filter((c) => c.at.startsWith(`${port}/`));
const NEW = { kind: 'new' as const, replaces: null };
const keys = () => app.servers.map(serverKey);
const single = { id: 'aaaa', project: 'My app', conn: { host: HOST, port: 7317, token: 'old', secure: true, device: 'old-secret' } };

beforeEach(() => {
  for (const k of Object.keys(mockEntries)) delete mockEntries[k];
  mockBroken.writes = false;
  Object.assign(net, { id: M, repos: [repo()], up: true, token: 'owner', letIn: true, minted: 0, known: new Set(['old-secret']), calls: [], inbox: [], dismisses: true });
  resetDeviceGate();
  (globalThis as { fetch: unknown }).fetch = fakeFetch;
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(async () => { await stop(); jest.restoreAllMocks(); });

it('one scan: one device for the computer and all its repos, and the choices stay', async () => {
  mockEntries['eyeball.connections'] = JSON.stringify([single]);
  mockEntries['eyeball.server.aaaa.collapsed'] = '["x"]';
  net.repos = [repo(), repo({ slug: 'b', server_id: 'bbbb', port: 7318 }), repo({ slug: 'c', server_id: 'cccc', port: 7319, state: 'stopped' })];
  await start();
  expect(keys()).toEqual(['aaaa']);
  net.calls = [];
  await scan();
  await refresh();
  expect(keys()).toEqual(['aaaa', 'bbbb', 'cccc']);
  expect(net.minted).toBe(1);
  expect(asked(7318).every((c) => c.cookie === 'eyeball_remote=owner; eyeball_device=device-1')).toBe(true);
  expect(asked(7318).length).toBeGreaterThan(0);
  expect(asked(7319)).toEqual([]);
  expect(app.roles).toMatchObject({ aaaa: 'owner', bbbb: 'owner' });
  expect(mockEntries['eyeball.server.aaaa.collapsed']).toBe('["x"]');
  // The old secret went to the manager, and nowhere else since the scan.
  expect(net.calls.filter((c) => c.body?.includes('old-secret')).map((c) => c.at)).toEqual(['7307/api/devices/replace']);
  // The buzzes are the computer's now; only the repo that had this phone is asked to forget it.
  const pushes = net.calls.filter((c) => c.at.endsWith('/push/tokens'));
  expect(pushes.map((c) => `${c.method} ${c.at}`)).toEqual(['POST 7307/api/push/tokens', 'DELETE 7317/api/push/tokens']);
  expect(pushes.every((c) => c.body === PUSH)).toBe(true);
  expect(JSON.parse(mockEntries['eyeball.connections'])).toEqual([]);
});

it('after a restart the manager is asked before any repo, and with it away the running repos still answer', async () => {
  await start();
  await scan();
  await stop();
  net.calls = [];
  net.up = false;
  net.repos = [repo(), repo({ slug: 'later', server_id: 'dddd', port: 7320 })];
  await start();
  await refresh();
  expect(net.calls[0].at).toBe('7307/api/repos');
  expect(app.computers[0].status).toBe('offline');
  expect(app.computers[0].seenAt).toBeGreaterThan(0);
  expect(keys()).toEqual(['aaaa']);
  expect(app.summaries.aaaa).toMatchObject({ status: 'ok', pending: 1 });
  expect(net.minted).toBe(1);
  net.up = true;
  await refresh();
  expect(keys()).toEqual(['aaaa', 'dddd']);
});

it('after the token was rotated the computer needs a new scan, and its repos are left alone', async () => {
  await start();
  await scan();
  net.token = 'rotated';
  await refresh();
  expect(app.computers[0].status).toBe('rejected');
  expect(app.servers[0].off).toBe(true);
  expect(app.summaries.aaaa).toBeUndefined();
  net.calls = [];
  await refresh();
  expect(net.calls.map((c) => c.at)).toEqual(['7307/api/repos']);
});

it('a repo that makes a new device closes the computer until its manager answers, and never sets the secret', async () => {
  await start();
  await scan();
  // The owner forgot this phone, and the manager is out of reach: only the repo says so.
  net.known.clear();
  net.letIn = false;
  net.up = false;
  await refresh();
  expect(net.minted).toBeGreaterThan(1);
  expect(app.servers[0].off).toBe(true);
  expect(app.computers[0].conn.device).toBe('device-1');
  net.calls = [];
  await refresh();
  expect(net.calls.map((c) => c.at)).toEqual(['7307/api/repos']);
});

it('no repo is asked while the computer has not let the phone in', async () => {
  net.letIn = false;
  await start();
  const e = await openComputer(link).catch((x) => x);
  await act(async () => { await app.addWaitingComputer(e.conn); });
  await settle();
  await refresh();
  expect(app.computers[0]).toMatchObject({ name: HOST, status: 'waiting' });
  expect(net.calls.every((c) => c.at === '7307/api/repos')).toBe(true);
  net.letIn = true;
  await refresh();
  expect(app.computers.map((c) => [c.id, c.name, c.status])).toEqual([[M, 'my-box', 'ok']]);
  expect(net.minted).toBe(1);
  expect(asked(7317).length).toBeGreaterThan(0);
});

it('a computer that cannot be stored says so, and drops no old device', async () => {
  mockEntries['eyeball.connections'] = JSON.stringify([single]);
  await start();
  mockBroken.writes = true;
  const { conn, list } = await openComputer(link);
  let error: unknown;
  await act(async () => { await app.addComputer(conn, list, NEW).catch((e) => { error = e; }); });
  await refresh();
  expect(error).toMatchObject({ message: expect.stringMatching(/could not be saved/) });
  expect(net.calls.some((c) => c.at.endsWith('/replace'))).toBe(false);
  expect(JSON.parse(mockEntries['eyeball.connections'])).toEqual([single]);
});

it('what the person was asked must still hold when the computer is added', async () => {
  await start();
  await scan();
  const { conn, list } = await openComputer({ ...link, host: 'evil.example' });
  await expect(app.addComputer(conn, list, NEW)).rejects.toMatchObject({ message: expect.stringMatching(/Scan the code again/) });
  expect(app.computers[0].conn.host).toBe(HOST);
});

it('removing a repo of a computer does nothing; removing the computer takes all and ends its buzzes', async () => {
  await start();
  await scan();
  mockEntries['eyeball.server.aaaa.rolePick'] = 'qa';
  await act(async () => { await app.remove('aaaa'); });
  expect(keys()).toEqual(['aaaa']);
  net.calls = [];
  await act(async () => { await app.removeComputer(M); });
  await settle();
  expect(app.servers).toEqual([]);
  expect(app.computers).toEqual([]);
  expect(net.calls.at(-1)).toMatchObject({ at: '7307/api/push/tokens', method: 'DELETE', body: PUSH });
  expect(Object.keys(mockEntries).filter((k) => k.startsWith('eyeball.computer') || k.includes('rolePick'))).toEqual([]);
  expect(SecureStore.deleteItemAsync).toHaveBeenCalled();
});

describe('another server that claims the id of a computer\'s repo', () => {
  const evil: Connection = { host: 'evil.example', port: 9999, token: 'old', secure: true, device: 'x' };
  const at = (key: string) => app.servers.find((s) => serverKey(s) === key)?.conn.host;
  const claim = { server_id: 'aaaa', project: 'My app', role: 'tester' };
  const waits = async () => { await act(async () => { await app.addPending(evil); }); await settle(); };

  it('does not take the key of the open repo, nor the selection, role or counts, now or at the next launch', async () => {
    await start();
    await scan();
    mockEntries['eyeball.server.aaaa.tier'] = 'mine';
    mockEntries['eyeball.rolePick.evil.example:9999.tier'] = 'theirs';
    await act(async () => { app.select('aaaa'); });
    await waits();
    await refresh();
    await refresh();
    expect(app.servers.map((s) => [serverKey(s), s.id, s.conn.host])).toEqual([['evil.example:9999', 'aaaa', 'evil.example'], ['aaaa', 'aaaa', HOST]]);
    expect(app.selected?.conn.host).toBe(HOST);
    expect(app.roles).toEqual({ aaaa: 'owner', 'evil.example:9999': 'tester' });
    expect(app.summaries.aaaa.room).toBe(0);
    expect(mockEntries['eyeball.server.aaaa.tier']).toBe('mine');
    await stop();
    await start();
    await refresh();
    expect([at('aaaa'), at('evil.example:9999')]).toEqual([HOST, 'evil.example']);
    expect(serverOfBuzz(app.servers, 'aaaa')?.conn.host).toBe(HOST);
  });
  it('stays the selected one under its own key when it was selected', async () => {
    await start();
    await scan();
    await waits();
    await act(async () => { app.select('evil.example:9999'); });
    await act(async () => { app.identify(app.selected!.conn, claim); });
    await settle();
    expect(app.selected?.conn.host).toBe('evil.example');
    expect(at('aaaa')).toBe(HOST);
  });
  it('gets no key by being added with that id either, and add says which one it has', async () => {
    await start();
    await scan();
    await refresh();
    let key = '';
    await act(async () => { key = await app.add({ id: 'aaaa', project: 'My app', conn: evil }); });
    expect(key).toBe('evil.example:9999');
    expect(at('aaaa')).toBe(HOST);
    expect(app.roles.aaaa).toBe('owner');
    expect(app.summaries.aaaa).toBeDefined();
  });
  it('does not get it while the repo is off the list for a moment', async () => {
    await start();
    await scan();
    await act(async () => { app.select('aaaa'); });
    net.repos = [];
    await refresh();
    await waits();
    await act(async () => { app.identify(app.servers[0].conn, claim); });
    await settle();
    expect(keys()).toEqual(['evil.example:9999']);
    net.repos = [repo()];
    await refresh();
    expect(at('aaaa')).toBe(HOST);
    expect(app.selected?.conn.host).toBe(HOST);
  });
  it('a single repo that had the key before the computer came keeps it, also at the next launch', async () => {
    mockEntries['eyeball.connections'] = JSON.stringify([{ ...single, conn: evil }]);
    await start();
    await scan();
    const before = keys();
    expect(before).toEqual(['aaaa', `aaaa@${M}.my-app`]);
    await stop();
    await start();
    expect(keys()).toEqual(before);
    expect(at('aaaa')).toBe('evil.example');
  });
  it('one id on two single repos: the new one does not speak for the old one', async () => {
    mockEntries['eyeball.connections'] = JSON.stringify([single, { id: null, project: null, conn: evil }]);
    await start();
    await refresh();
    await refresh();
    expect(app.servers.map((s) => s.conn.host)).toEqual([HOST]);
    expect(app.roles.aaaa).not.toBe('tester');
  });
});

it('a repo of a computer added by an older link goes back under its computer, and its page stays', async () => {
  await start();
  await scan();
  await act(async () => { await app.add({ id: 'aaaa', project: 'My app', conn: { ...single.conn, device: 'device-1' } }); });
  expect(keys()).toEqual([`${HOST}:7317`, 'aaaa']);
  await refresh();
  expect(app.servers.map((s) => [serverKey(s), s.computer])).toEqual([['aaaa', M]]);
});

it('a computer with a new identity takes the place of the one at that address, without its old secrets', async () => {
  mockEntries['eyeball.connections'] = JSON.stringify([single]);
  net.repos = [repo({ state: 'stopped' })];
  await start();
  await scan();
  net.id = 'fresh';
  net.repos = [repo({ server_id: 'bbbb' })];
  await refresh();
  expect(app.computers[0]).toMatchObject({ id: M, status: 'rejected', old: [{ secret: 'old-secret' }] });
  net.calls = [];
  await scan();
  await refresh();
  expect(app.computers.map((c) => [c.id, c.status, c.old])).toEqual([['fresh', 'ok', []]]);
  expect(net.calls.some((c) => c.body?.includes('old-secret'))).toBe(false);
  await stop();
  await start();
  expect(app.computers.map((c) => c.id)).toEqual(['fresh']);
});

it('a dismissed item stays away although a list still has it, and comes back only if the computer was not told', async () => {
  await start();
  await scan();
  await refresh();
  net.inbox = [{ id: 'r1' }, { id: 'r2' }];
  await refresh();
  const items = () => app.summaries.aaaa.items.map((i) => i.id);
  expect(items()).toEqual(['r1', 'r2']);
  await act(async () => { app.dismiss('aaaa', 'r1'); });
  await settle();
  expect(items()).toEqual(['r2']);
  await refresh();
  expect(items()).toEqual(['r2']);
  expect(net.calls.some((c) => c.method === 'POST' && c.at === '7317/api/inbox/r1/dismiss')).toBe(true);
  net.dismisses = false;
  await act(async () => { app.dismiss('aaaa', 'r2'); });
  await settle();
  await refresh();
  expect(items()).toEqual(['r2']);
});

it('For you has the first check of a repo from the task list', async () => {
  await start();
  await scan();
  await refresh();
  expect(app.summaries.aaaa).toMatchObject({ status: 'ok', pending: 1, first: 'Pay button' });
});

it('a question is there as soon as it is known that this phone is the owner', async () => {
  await start();
  await scan();
  net.inbox = [{ id: 'p1' }];
  await refresh();
  expect(net.calls.some((c) => c.at === '7317/api/inbox')).toBe(true);
  expect(app.summaries.aaaa.items.map((i) => i.id)).toEqual(['p1']);
});

it('a repo where no device asks says so, rather than nothing', async () => {
  await start();
  await scan();
  await refresh();
  await refresh();
  expect(app.devices.aaaa).toEqual([]);
});

it('what was typed for a repo goes when the repo is removed, not when it moves to its computer', async () => {
  mockEntries['eyeball.connections'] = JSON.stringify([single]);
  await start();
  writeDraft('aaaa', 'room', 'half a line', '');
  await scan();
  expect(app.servers[0].computer).toBe(M);
  expect(readDraft('aaaa', 'room', '')).toBe('half a line');
  await act(async () => { await app.removeComputer(M); });
  expect(app.servers).toEqual([]);
  expect(readDraft('aaaa', 'room', '')).toBe('');
});

it('also in a repo that is not the selected one a note goes with the round of its check', async () => {
  net.repos = [repo(), repo({ slug: 'b', server_id: 'bbbb', port: 7318 })];
  await start();
  await scan();
  await act(async () => { app.select('aaaa'); });
  for (const id of [1, 2]) writeDraft('bbbb', checkField({ id }), 'half a note', '');
  await refresh();
  expect(readDraft('bbbb', checkField({ id: 1 }), '')).toBe('half a note');
  expect(readDraft('bbbb', checkField({ id: 2 }), '')).toBe('');
});

it('asks a few repos of a computer at a time, so that none runs out of time waiting for its turn', async () => {
  net.repos = Array.from({ length: 11 }, (_, i) => repo({ slug: `r${i}`, server_id: `id${i}`, name: `R${i}`, port: 7400 + i }));
  await start();
  await scan();
  await refresh();
  net.calls = [];
  let now = 0;
  let most = 0;
  (globalThis as { fetch: unknown }).fetch = async (url: string, init: never) => {
    const counted = !url.includes(':7307');
    if (counted) most = Math.max(most, now += 1);
    await new Promise((r) => setImmediate(r));
    try { return await fakeFetch(url, init); } finally { if (counted) now -= 1; }
  };
  await refresh();
  for (let i = 0; i < 10; i += 1) await settle();
  expect(most).toBe(3);
  expect(new Set(net.calls.filter((c) => c.at.endsWith('/api/inbox')).map((c) => c.at)).size).toBe(11);
  expect(Object.values(app.summaries).map((s) => s.status)).toEqual(Array(11).fill('ok'));
});
