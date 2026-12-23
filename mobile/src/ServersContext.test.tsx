import * as SecureStore from 'expo-secure-store';
import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { resetDeviceGate } from './api';
import type { RepoRow } from './computers';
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
  repos: [] as RepoRow[], up: true, token: 'owner', letIn: true, minted: 0, known: new Set<string>(),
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
  if (path === '/api/repos') return ok({ machine: { id: M, name: 'my-box', terminal_lock: 'required' }, repos: net.repos });
  if (path === '/api/config') return ok({ server_id: row!.server_id, project: row!.name, role: 'owner' });
  if (path === '/api/tasks') return ok({ tasks: [{ id: 1 }], counts: {} });
  if (path === '/api/inbox') return ok({ items: [] });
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
  await act(async () => { await app.addComputer(conn, list, app.computers.length ? 'again' : 'new'); });
  await settle();
}
const asked = (port: number) => net.calls.filter((c) => c.at.startsWith(`${port}/`));
const keys = () => app.servers.map(serverKey);
const single = { id: 'aaaa', project: 'My app', conn: { host: HOST, port: 7317, token: 'old', secure: true, device: 'old-secret' } };

beforeEach(() => {
  for (const k of Object.keys(mockEntries)) delete mockEntries[k];
  mockBroken.writes = false;
  Object.assign(net, { repos: [repo()], up: true, token: 'owner', letIn: true, minted: 0, known: new Set(['old-secret']), calls: [] });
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
  await act(async () => { await app.addComputer(conn, list, 'new').catch((e) => { error = e; }); });
  await refresh();
  expect(error).toMatchObject({ message: expect.stringMatching(/could not be saved/) });
  expect(net.calls.some((c) => c.at.endsWith('/replace'))).toBe(false);
  expect(JSON.parse(mockEntries['eyeball.connections'])).toEqual([single]);
});

it('what the person was asked must still hold when the computer is added', async () => {
  await start();
  await scan();
  const { conn, list } = await openComputer({ ...link, host: 'evil.example' });
  await expect(app.addComputer(conn, list, 'new')).rejects.toMatchObject({ message: expect.stringMatching(/Scan the code again/) });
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
