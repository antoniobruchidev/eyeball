import { ApiError } from './api';
import { ComputerSync, type SyncDeps } from './computerSync';
import {
  addWaiting, keepToken, listServers, mergeComputer, nextAccess, removeComputer, type Access, type Computer, type RepoList, type RepoRow, type State,
} from './computers';
import type { Connection } from './types';

const HOST = 'my-box.example.ts.net';
const M = 'abcdef0123456789';
const conn: Connection = { host: HOST, port: 7307, token: 'owner', secure: true, device: 'dev' };
const row = (over: Partial<RepoRow> = {}): RepoRow => ({
  slug: 'my-app', server_id: 'aaaa', name: 'My app', state: 'running', port: 7317, secure: true, remote: true, host: null,
  to_check: 0, failed: 0, hooks: 'ok', outdated: false, log: [], ...over,
});
const computer = (over: Partial<Computer> = {}): Computer => ({
  id: M, name: 'my-box', conn, repos: [row()], seenAt: 1000, old: [], buzzes: [], ...over,
});
const listOf = (repos: RepoRow[], id = M): RepoList => ({ machine: { id, name: 'my-box', terminal_lock: 'required' }, repos });
const old = [{ serverId: 'aaaa', secret: 's1', host: HOST }];
const flush = async () => { for (let i = 0; i < 5; i += 1) await new Promise((r) => setImmediate(r)); };
const fail = (kind: ConstructorParameters<typeof ApiError>[0]) => new ApiError(kind, kind);

function make(computers: Computer[], over: Partial<SyncDeps> = {}) {
  const world = { state: { singles: [], computers } as State, access: {} as Record<string, Access>, stored: true };
  const deps = {
    state: () => world.state,
    servers: () => listServers(world.state, world.access, []),
    commit: jest.fn((next: State) => { world.state = next; }),
    stored: async () => world.stored,
    setAccess: jest.fn((id: string, change: (prev: Access | undefined) => Access) => { world.access = { ...world.access, [id]: change(world.access[id]) }; }),
    renamed: jest.fn(),
    now: () => 5000,
    listRepos: jest.fn(async (_c: Connection) => listOf([row()])),
    replaceDevices: jest.fn(async (_c: Connection, _s: string[]) => true),
    pushToken: jest.fn(async (): Promise<string | null> => 'push'),
    registerPush: jest.fn(async (_c: Connection, _t: string) => true),
    unregisterPush: jest.fn(async (_c: Connection, _t: string) => {}),
  };
  Object.assign(deps, over);
  return { world, deps, sync: new ComputerSync(deps) };
}
const tick = async (sync: ComputerSync) => { await sync.poll(); await flush(); };

describe('the list', () => {
  it('is taken as it comes, and opens the computer', async () => {
    const { world, deps, sync } = make([computer()]);
    deps.listRepos.mockResolvedValue(listOf([row(), row({ slug: 'b', server_id: 'bbbb' })]));
    await tick(sync);
    expect(world.state.computers[0].repos).toHaveLength(2);
    expect(world.access[M]).toEqual({ status: 'ok', open: true, lock: 'required' });
  });
  it('a refused token concerns that computer only, and its data stays', async () => {
    const other = computer({ id: 'other', conn: { ...conn, host: 'b' } });
    const { world, deps, sync } = make([computer(), other]);
    deps.listRepos.mockImplementation(async (c) => { if (c.host === HOST) throw fail('unauthorized'); return listOf([row()], 'other'); });
    await tick(sync);
    expect(world.access[M]).toMatchObject({ status: 'rejected', open: false });
    expect(world.access.other).toMatchObject({ status: 'ok', open: true });
    expect(world.state.computers[0]).toEqual(computer());
  });
  it('an unreachable manager keeps the last list, and an odd answer changes nothing', async () => {
    const { world, deps, sync } = make([computer()]);
    deps.listRepos.mockRejectedValue(fail('unreachable'));
    await tick(sync);
    expect(world.access[M]).toMatchObject({ status: 'offline', open: true });
    deps.listRepos.mockRejectedValue(fail('server'));
    await tick(sync);
    expect(world.access[M]).toMatchObject({ status: 'offline', open: true });
    expect(world.state.computers).toEqual([computer()]);
  });
  it('another computer at that address needs a new scan', async () => {
    const { world, deps, sync } = make([computer()]);
    deps.listRepos.mockResolvedValue(listOf([], 'ffff'));
    await tick(sync);
    expect(world.access[M]).toMatchObject({ status: 'rejected', open: false });
    expect(world.state.computers).toEqual([computer()]);
    expect(deps.registerPush).not.toHaveBeenCalled();
  });
  it('a computer that lets the phone in at last is known by its real id', async () => {
    const waiting = addWaiting({ singles: [], computers: [] }, conn).computers;
    const { world, deps, sync } = make(waiting);
    deps.listRepos.mockRejectedValueOnce(fail('pending'));
    await tick(sync);
    expect(world.access[waiting[0].id]).toMatchObject({ status: 'waiting', open: false });
    await tick(sync);
    expect(world.state.computers.map((c) => c.id)).toEqual([M]);
    expect(world.access[M]).toMatchObject({ status: 'ok', open: true });
    expect(deps.renamed).toHaveBeenCalledWith(waiting[0].id, M);
  });
});

describe('answers that come late', () => {
  function held() {
    const w = make([computer({ old })]);
    let answer!: (l: RepoList) => void;
    let refuse!: (e: unknown) => void;
    w.deps.listRepos.mockImplementationOnce(() => new Promise((res, rej) => { answer = res; refuse = rej; }));
    return { ...w, answer: (l: RepoList) => answer(l), refuse: (e: unknown) => refuse(e) };
  }
  it('after the computer was removed: it does not come back', async () => {
    const { world, deps, sync, answer } = held();
    const poll = sync.poll();
    world.state = removeComputer(world.state, M);
    sync.forget(M);
    answer(listOf([row()]));
    await poll;
    await flush();
    expect(world.state.computers).toEqual([]);
    expect(world.access).toEqual({});
    expect(deps.replaceDevices).not.toHaveBeenCalled();
  });
  it('after a second scan: the old token\'s refusal does not close the computer', async () => {
    const { world, sync, refuse } = held();
    const poll = sync.poll();
    world.state = mergeComputer(world.state, computer({ conn: { ...conn, token: 'fresh' } }));
    world.access = { [M]: nextAccess(undefined, 'ok') };
    // The new connection is asked at once, though the old answer is still out.
    void sync.poll();
    refuse(fail('unauthorized'));
    await poll;
    await flush();
    expect(world.access[M].status).toBe('ok');
    expect(world.state.computers[0].conn.token).toBe('fresh');
  });
  it('after the token was rotated here: the old token\'s refusal does not count', async () => {
    const { world, sync, refuse } = held();
    const poll = sync.poll();
    world.state = keepToken(world.state, [], world.state.computers[0].conn, 'rotated')!;
    refuse(fail('unauthorized'));
    await poll;
    expect(world.access[M]).toBeUndefined();
  });
  it('one that brought the device secret still counts', async () => {
    const { world, sync, answer } = held();
    const poll = sync.poll();
    world.state = { ...world.state, computers: [computer({ conn: { ...conn, device: 'fresh' } })] };
    answer(listOf([]));
    await poll;
    expect(world.state.computers[0].repos).toEqual([]);
    expect(world.state.computers[0].conn.device).toBe('fresh');
  });
});

describe('old secrets', () => {
  it('go to the manager once it let the phone in, and are dropped after that', async () => {
    const { world, deps, sync } = make([computer({ old })]);
    deps.listRepos.mockRejectedValueOnce(fail('pending'));
    await tick(sync);
    expect(deps.replaceDevices).not.toHaveBeenCalled();
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledWith(world.state.computers[0].conn, ['s1']);
    expect(world.state.computers[0].old).toEqual([]);
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledTimes(1);
  });
  it('do not go before the computer itself is stored: the old entries would be all that is left', async () => {
    const { world, deps, sync } = make([computer({ old })]);
    world.stored = false;
    await tick(sync);
    expect(deps.replaceDevices).not.toHaveBeenCalled();
    world.stored = true;
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledTimes(1);
  });
  it('of a repo that does not run stay, and go again once it does', async () => {
    const { world, deps, sync } = make([computer({ old })]);
    deps.listRepos.mockResolvedValue(listOf([row({ state: 'stopped' })]));
    await tick(sync);
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledTimes(1);
    expect(world.state.computers[0].old).toEqual(old);
    deps.listRepos.mockResolvedValue(listOf([row()]));
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledTimes(2);
    expect(world.state.computers[0].old).toEqual([]);
  });
  it('stay after a failure: tried again when out of reach, and next launch when refused or unknown', async () => {
    const { world, deps, sync } = make([computer({ old })]);
    deps.replaceDevices.mockRejectedValueOnce(fail('unreachable')).mockResolvedValue(false);
    await tick(sync);
    await tick(sync);
    await tick(sync);
    expect(deps.replaceDevices).toHaveBeenCalledTimes(2);
    expect(world.state.computers[0].old).toEqual(old);
    expect(deps.registerPush).toHaveBeenCalledTimes(1);
  });
});

describe('buzzes', () => {
  const moved = { buzzes: ['aaaa', 'bbbb'], repos: [row(), row({ slug: 'b', server_id: 'bbbb', port: 7318, state: 'stopped' })] };
  it('register once per launch with the manager, then the repo that was single forgets the phone', async () => {
    const { world, deps, sync } = make([computer(moved)]);
    deps.listRepos.mockResolvedValue(listOf(moved.repos));
    await tick(sync);
    await tick(sync);
    expect(deps.registerPush.mock.calls).toEqual([[conn, 'push']]);
    expect(deps.unregisterPush.mock.calls).toEqual([[{ ...conn, port: 7317 }, 'push']]);
    expect(world.state.computers[0].buzzes).toEqual(['bbbb']);
  });
  it('a repo keeps the phone while the manager has not taken it', async () => {
    for (const taken of [async () => false, async () => { throw fail('server'); }]) {
      const { world, deps, sync } = make([computer(moved)], { registerPush: jest.fn(taken) });
      await tick(sync);
      await tick(sync);
      expect(deps.registerPush).toHaveBeenCalledTimes(1);
      expect(deps.unregisterPush).not.toHaveBeenCalled();
      expect(world.state.computers[0].buzzes).toEqual(moved.buzzes);
    }
  });
  it('a repo that runs an older eyeball keeps the phone and its old device, or it would fall silent', async () => {
    const { world, deps, sync } = make([computer({ ...moved, old })]);
    deps.listRepos.mockResolvedValue(listOf([row({ outdated: true })]));
    await tick(sync);
    expect(deps.registerPush).toHaveBeenCalled();
    expect(deps.unregisterPush).not.toHaveBeenCalled();
    expect(deps.replaceDevices).not.toHaveBeenCalled();
    expect(world.state.computers[0].old).toEqual(old);
    deps.listRepos.mockResolvedValue(listOf([row()]));
    await tick(sync);
    expect(deps.replaceDevices.mock.calls.map(([, secrets]) => secrets)).toEqual([['s1']]);
    expect(deps.unregisterPush).toHaveBeenCalledTimes(1);
    expect(world.state.computers[0].old).toEqual([]);
  });
  it('a push token that could not be had is asked for again, but not at every poll', async () => {
    let now = 0;
    const pushToken = jest.fn(async (): Promise<string | null> => 'push').mockResolvedValueOnce(null);
    const { deps, sync } = make([computer()], { pushToken, now: () => now });
    await tick(sync);
    now = 5000;
    await tick(sync);
    expect(pushToken).toHaveBeenCalledTimes(1);
    now = 120_000;
    await tick(sync);
    expect(deps.registerPush).toHaveBeenCalledTimes(1);
  });
  it('registers again after the phone was turned away and let in, as the computer forgot it', async () => {
    const { deps, sync } = make([computer()]);
    await tick(sync);
    deps.listRepos.mockRejectedValueOnce(fail('denied'));
    await tick(sync);
    await tick(sync);
    expect(deps.registerPush).toHaveBeenCalledTimes(2);
  });
  it('a registration that lands after the removal is taken back', async () => {
    let land!: (taken: boolean) => void;
    const { world, deps, sync } = make([computer()], { registerPush: jest.fn(() => new Promise<boolean>((r) => { land = r; })) });
    await tick(sync);
    world.state = removeComputer(world.state, M);
    sync.forget(M);
    land(true);
    await flush();
    expect(deps.unregisterPush).toHaveBeenCalledWith(conn, 'push');
  });
  it('asks for nothing when notifications are not allowed', async () => {
    const { deps, sync } = make([computer(moved)], { pushToken: jest.fn(async () => null) });
    await tick(sync);
    expect(deps.registerPush).not.toHaveBeenCalled();
    expect(deps.unregisterPush).not.toHaveBeenCalled();
  });
});
