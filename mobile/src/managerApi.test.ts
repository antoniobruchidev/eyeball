import { ApiError, resetDeviceGate } from './api';
import {
  listRepos, openComputer, registerPush, replaceDevices, restartRepo, startRepo, stopRepo, unregisterPush,
} from './managerApi';
import type { Connection } from './types';

const conn: Connection = { host: 'my-box.example.ts.net', port: 7307, token: 'owner', secure: true, device: 'dev' };
const BASE = 'https://my-box.example.ts.net:7307';
const machine = { id: 'abcdef0123456789', instance: 'i', name: 'my-box', terminal_lock: 'required', remote: true };
const repo = {
  slug: 'my-app', server_id: 'aaaa', name: 'My app', path: '/secret/place', state: 'running', port: 7317, preview_port: 1,
  secure: true, remote: true, host: null, to_check: 2, failed: 0, at_boot: true, outdated: false, hooks: 'ok', log: [],
};

function answer(status: number, body: unknown, extra: { url?: string; device?: string } = {}) {
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  const res = {
    ok: status < 300, status, url: extra.url ?? `${BASE}/api/repos`,
    headers: { get: (n: string) => (n === 'x-eyeball-device' ? extra.device ?? null : null) },
    json: async () => JSON.parse(text),
    clone: () => res,
  };
  return res;
}
const fetchMock = jest.fn();
const last = () => {
  const [url, init] = fetchMock.mock.calls.at(-1)!;
  return { url, method: init.method ?? 'GET', headers: init.headers, body: init.body === undefined ? undefined : JSON.parse(init.body) };
};
const failure = (p: Promise<unknown>): Promise<ApiError> => p.then(() => { throw new Error('did not fail'); }, (e) => e);

beforeEach(() => {
  resetDeviceGate();
  fetchMock.mockReset();
  (globalThis as { fetch: unknown }).fetch = fetchMock;
});

describe('listRepos', () => {
  it('reads the computer and its repos, without the path', async () => {
    fetchMock.mockResolvedValue(answer(200, { machine, repos: [repo] }));
    const list = await listRepos(conn);
    expect(list.machine).toEqual({ id: machine.id, name: 'my-box', terminal_lock: 'required' });
    expect(list.repos).toEqual([{
      slug: 'my-app', server_id: 'aaaa', name: 'My app', state: 'running', port: 7317, secure: true, remote: true, host: null,
      to_check: 2, failed: 0, hooks: 'ok', outdated: false, log: [],
    }]);
    expect(last().headers.cookie).toBe('eyeball_remote=owner; eyeball_device=dev');
  });
  it('reads a computer without repos', async () => {
    fetchMock.mockResolvedValue(answer(200, { machine, repos: [] }));
    expect((await listRepos(conn)).repos).toEqual([]);
  });
  it('never takes an answer that is no repo list for "no repos"', async () => {
    const odd = [{}, [], null, { repos: [] }, { machine }, { machine, repos: {} }, { machine: { ...machine, id: 'a/b' }, repos: [] },
      { machine, repos: [repo, { name: 'no slug' }] }, '<html>hello</html>'];
    for (const body of odd) {
      fetchMock.mockResolvedValue(answer(200, body));
      expect(await failure(listRepos(conn))).toMatchObject({ kind: 'server' });
    }
    fetchMock.mockResolvedValue(answer(404, { detail: 'Not Found' }));
    expect(await failure(listRepos(conn))).toMatchObject({ kind: 'server', message: expect.stringMatching(/^Update Eyeball on the computer/) });
  });
  it('tells a refused token from an odd page', async () => {
    fetchMock.mockResolvedValue(answer(200, '<html>login</html>', { url: `${BASE}/login` }));
    expect(await failure(listRepos(conn))).toMatchObject({ kind: 'unauthorized' });
    fetchMock.mockResolvedValue(answer(401, 'remote access requires login'));
    expect(await failure(listRepos(conn))).toMatchObject({ kind: 'unauthorized' });
  });
});

describe('openComputer', () => {
  const link: Connection = { host: conn.host, port: 7307, token: 'owner', secure: true, pair: 'code' };
  it('shows the pairing code and returns the connection to save: with the new device, without the code', async () => {
    fetchMock.mockResolvedValue(answer(200, { machine, repos: [] }, { device: 'minted' }));
    expect((await openComputer(link)).conn).toEqual({ host: conn.host, port: 7307, token: 'owner', secure: true, device: 'minted' });
    expect(last().headers['x-eyeball-pair']).toBe('code');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it('a second try at the same address still knows the device, which no answer names again', async () => {
    fetchMock.mockResolvedValueOnce(answer(200, { machine, repos: [] }, { device: 'minted' }));
    await openComputer(link);
    fetchMock.mockResolvedValue(answer(200, { machine, repos: [] }));
    expect((await openComputer(link)).conn.device).toBe('minted');
  });
  it('a phone that is not let in yet gets the connection to wait with', async () => {
    fetchMock.mockResolvedValue(answer(403, { detail: 'device_pending' }, { device: 'minted' }));
    expect(await failure(openComputer(link))).toMatchObject({ kind: 'pending', conn: { device: 'minted' } });
    expect((await failure(openComputer(link))).conn).not.toHaveProperty('pair');
  });
});

describe('actions', () => {
  it('start, stop and restart carry the unlock, and say when sessions would end', async () => {
    fetchMock.mockResolvedValue(answer(202, { ok: true }));
    await startRepo(conn, 'my-app', 'unl');
    expect(last()).toMatchObject({ url: `${BASE}/api/repos/my-app/start`, method: 'POST', headers: { 'x-eyeball-terminal-unlock': 'unl' } });
    expect(await stopRepo(conn, 'my-app', true, 'unl')).toEqual({ done: true });
    expect(last()).toMatchObject({ url: `${BASE}/api/repos/my-app/stop`, body: { confirm: true } });
    fetchMock.mockResolvedValue(answer(409, { detail: 'open terminal sessions would end', sessions: 2 }));
    expect(await restartRepo(conn, 'my-app', false, 'unl')).toEqual({ done: false, sessions: 2 });
    fetchMock.mockResolvedValue(answer(409, { detail: 'open terminal sessions would end', sessions: null }));
    expect(await stopRepo(conn, 'my-app', false, 'unl')).toEqual({ done: false, sessions: null });
    fetchMock.mockResolvedValue(answer(409, { detail: 'my-app is already running' }));
    expect(await failure(restartRepo(conn, 'my-app', false, 'unl'))).toMatchObject({ kind: 'server', message: 'my-app is already running' });
    fetchMock.mockResolvedValue(answer(403, { detail: 'locked', locked: true }));
    expect(await failure(startRepo(conn, 'my-app'))).toMatchObject({ kind: 'locked', lockReason: 'locked' });
  });
  it('replaces old devices, a hundred at a time', async () => {
    fetchMock.mockResolvedValue(answer(200, { replaced: 1 }));
    expect(await replaceDevices(conn, ['s1'])).toBe(true);
    expect(last()).toMatchObject({ url: `${BASE}/api/devices/replace`, method: 'POST', body: { secrets: ['s1'] } });
    fetchMock.mockClear();
    await replaceDevices(conn, Array.from({ length: 101 }, (_, i) => `s${i}`));
    expect(fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body).secrets.length)).toEqual([100, 1]);
  });
  it('an older manager without these routes is no error', async () => {
    fetchMock.mockResolvedValue(answer(404, { detail: 'Not Found' }));
    expect(await replaceDevices(conn, ['s1'])).toBe(false);
    expect(await registerPush(conn, 'ExponentPushToken[abc]')).toBe(false);
  });
  it('registers and unregisters the phone for the whole computer', async () => {
    fetchMock.mockResolvedValue(answer(204, ''));
    expect(await registerPush(conn, 'ExponentPushToken[abc]')).toBe(true);
    expect(last()).toMatchObject({ url: `${BASE}/api/push/tokens`, method: 'POST', body: { token: 'ExponentPushToken[abc]' } });
    await unregisterPush(conn, 'ExponentPushToken[abc]');
    expect(last().method).toBe('DELETE');
  });
});
