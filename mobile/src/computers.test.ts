import {
  addWaiting, changedKeys, cleanName, dropBuzz, dropOld, keepDevice, keepSecure, knownDevice, listServers,
  mergeComputer, moveProven, nextAccess, oldKey, removeComputer, repoConnection, rowOf, scanPlan, secretsToSend,
  serverOfBuzz, takeList, unlockGroup, type Access, type Computer, type RepoList, type RepoRow, type State,
} from './computers';
import { computerLine, offLine, scanQuestion } from './computerText';
import { serverKey, type Server } from './servers';
import type { Connection } from './types';

const HOST = 'my-box.example.ts.net';
const M = 'abcdef0123456789';
const conn: Connection = { host: HOST, port: 7307, token: 'owner', secure: true, device: 'new-secret' };
const row = (over: Partial<RepoRow> = {}): RepoRow => ({
  slug: 'my-app', server_id: 'aaaa', name: 'My app', state: 'running', port: 7317, secure: true, remote: true, host: null,
  to_check: 0, failed: 0, hooks: 'ok', outdated: false, log: [], ...over,
});
const computer = (over: Partial<Computer> = {}): Computer => ({
  id: M, name: 'my-box', conn, repos: [row()], seenAt: 1000, old: [], buzzes: [], ...over,
});
const single = (over: Partial<Connection> = {}, id: string | null = 'aaaa'): Server => ({
  id, project: id && 'My app', conn: { host: HOST, port: 7317, token: 'old-token', secure: true, device: 'old-secret', ...over },
});
const state = (singles: Server[] = [], computers: Computer[] = []): State => ({ singles, computers });
const list = (repos: RepoRow[], id = M, name = 'my-box'): RepoList => ({ machine: { id, name, terminal_lock: 'required' }, repos });
const OPEN: Record<string, Access> = { [M]: { status: 'ok', open: true, lock: 'required' } };
const servers = (s: State, access = OPEN, prev: Server[] = []) => listServers(s, access, prev);

describe('repoConnection', () => {
  it('uses the computer\'s token and device, at the manager\'s host unless the repo has its own', () => {
    expect(repoConnection(computer(), row())).toEqual({ ...conn, port: 7317 });
    expect(repoConnection(computer(), row({ host: 'fd7a::7', secure: false }))).toEqual({ ...conn, host: 'fd7a::7', port: 7317, secure: false });
  });
  it('is null for a repo with no address', () => {
    expect(repoConnection(computer(), row({ server_id: null }))).toBeNull();
    expect(repoConnection(computer(), row({ port: null }))).toBeNull();
    expect(repoConnection(computer(), row({ remote: false }))).toBeNull();
  });
});

describe('rowOf', () => {
  it('reads a row, and drops the path', () => {
    const { log, ...sent } = row();
    expect(rowOf({ ...sent, log, path: '/secret/place', preview_port: 1, at_boot: true })).toEqual(row());
  });
  it('refuses a slug that could change the address it is put in', () => {
    for (const slug of ['..', '.', 'a/b', '', 7, undefined]) expect(rowOf({ ...row(), slug })).toBeNull();
  });
  it('takes a long slug: one refused row would make the whole list unreadable', () => {
    expect(rowOf({ ...row(), slug: 'a'.repeat(300) })!.slug).toHaveLength(300);
  });
  it('takes nothing for an address that is not a plain host and port', () => {
    for (const host of ['evil.example/x', 'user@evil.example', 'a b', 'x#y', 'http://x', '']) {
      expect(repoConnection(computer(), rowOf({ ...row(), host })!)).toBeNull();
    }
    for (const port of [0, 70000, 1.5, '7317']) expect(rowOf({ ...row(), port })!.port).toBeNull();
    expect(rowOf({ ...row(), server_id: 'a b' })!.server_id).toBeNull();
  });
  it('reads a state it does not know as stopped, so the repo is not contacted', () => {
    expect(rowOf({ ...row(), state: 'dreaming' })!.state).toBe('stopped');
  });
  it('shows a name as one short line', () => {
    expect(cleanName('a\nb\u202ec', 'x')).toBe('a b c');
    expect([...cleanName('é'.repeat(500), 'x')]).toHaveLength(60);
    expect(cleanName('  ', 'my-app')).toBe('my-app');
  });
});

describe('mergeComputer', () => {
  it('moves a single repo with the same id and host, ignoring case, port and name', () => {
    const next = mergeComputer(state([single({ host: HOST.toUpperCase(), port: 9999 }), single({}, 'other')]), computer());
    expect(next.singles.map((s) => s.id)).toEqual(['other']);
    expect(next.computers[0].old).toEqual([{ serverId: 'aaaa', secret: 'old-secret', host: HOST.toUpperCase() }]);
    expect(next.computers[0].buzzes).toEqual(['aaaa']);
    // The choices are kept by server id, and the key stays the id.
    expect(servers(next).map(serverKey)).toEqual(['other', 'aaaa']);
  });
  it('with another host the single repo stays, and the new one is beside it under its own key', () => {
    const next = mergeComputer(state([single({ host: '100.64.0.7' })]), computer());
    expect(next.singles).toHaveLength(1);
    expect(next.computers[0].old).toEqual([]);
    expect(servers(next).map(serverKey)).toEqual(['aaaa', `aaaa@${M}.my-app`]);
  });
  it('leaves an entry whose repo the phone does not know', () => {
    expect(mergeComputer(state([single({}, null)]), computer()).singles).toHaveLength(1);
  });
  it('leaves a repo that has no address yet, so that it stays reachable', () => {
    expect(mergeComputer(state([single()]), computer({ repos: [row({ port: null })] })).singles).toHaveLength(1);
  });
  it('a repo with an address of its own moves once it answered there with the computer\'s token', () => {
    // Anyone can list a known id at a known host: that alone must not take the repo away.
    const own = computer({ repos: [row({ host: 'repo.example.ts.net' })] });
    expect(moveProven(mergeComputer(state([single()]), own), M, 'aaaa').singles).toHaveLength(1);
    const listed = mergeComputer(state([single({ host: 'repo.example.ts.net' })]), own);
    expect(listed.singles).toHaveLength(1);
    expect(moveProven(listed, M, 'other')).toBe(listed);
    expect(moveProven(listed, M, 'aaaa')).toMatchObject({ singles: [], computers: [{ old: [{ host: 'repo.example.ts.net' }] }] });
  });
  it('keeps no secret where there was none, and never the computer\'s own', () => {
    expect(mergeComputer(state([single({ device: undefined })]), computer()).computers[0]).toMatchObject({ old: [], buzzes: ['aaaa'] });
    expect(mergeComputer(state([single({ device: 'new-secret' })]), computer()).computers[0].old).toEqual([]);
  });
  it('a second scan of the same computer changes its connection and nothing else', () => {
    const old = [{ serverId: 'zzzz', secret: 's', host: HOST }];
    const before = state([], [computer({ old, buzzes: ['zzzz'] })]);
    const next = mergeComputer(before, computer({ conn: { ...conn, token: 'fresh', device: undefined }, seenAt: 1000 }));
    expect(next.computers).toEqual([{ ...before.computers[0], conn: { ...conn, token: 'fresh' } }]);
  });
  it('the known device secret does not go along to another host', () => {
    const next = mergeComputer(state([], [computer()]), computer({ conn: { host: '100.64.0.7', port: 7307, token: 't', secure: true } }));
    expect(next.computers).toHaveLength(1);
    expect(next.computers[0].conn.device).toBeUndefined();
  });
  it('is the same after an interrupted move is done again', () => {
    const once = mergeComputer(state([single()]), computer());
    expect(mergeComputer({ ...once, singles: [single()] }, computer())).toEqual(once);
  });
});

describe('a second scan', () => {
  const known = [computer()];
  it('sends the known device only to the same host, and never over http once it was https', () => {
    expect(knownDevice(known, { ...conn, device: undefined })).toBe('new-secret');
    expect(knownDevice(known, { ...conn, host: HOST.toUpperCase(), port: 7308 })).toBe('new-secret');
    expect(knownDevice(known, { ...conn, host: '100.64.0.7' })).toBeUndefined();
    expect(knownDevice(known, { ...conn, secure: false })).toBeUndefined();
  });
  it('does not guess between two computers on one host', () => {
    const two = [computer(), computer({ id: 'other', conn: { ...conn, port: 7400, device: 'd2' } })];
    expect(knownDevice(two, { ...conn, port: 7400 })).toBe('d2');
    expect(knownDevice(two, { ...conn, port: 7500 })).toBeUndefined();
  });
  it('tells a new computer, the same one, one that moved and one that would lose https apart', () => {
    const kind = (computers: Computer[], id: string, c: Connection) => scanPlan(computers, id, c).kind;
    expect(kind(known, 'other', { ...conn, port: 7308 })).toBe('new');
    expect(kind(known, M, { ...conn, port: 7308 })).toBe('again');
    expect(kind(known, M, { ...conn, host: 'evil.example' })).toBe('moved');
    expect(kind(known, M, { ...conn, secure: false })).toBe('downgrade');
    expect(kind(known, 'other', { ...conn, secure: false })).toBe('downgrade');
    expect(kind([computer({ conn: { ...conn, secure: false } })], M, conn)).toBe('again');
  });
  it('one with another identity replaces the one at that very address, and only there', () => {
    expect(scanPlan(known, 'other', conn)).toEqual({ kind: 'new', replaces: M });
    expect(scanPlan(known, M, conn).replaces).toBeNull();
    expect(scanPlan(known, 'other', { ...conn, port: 7308 }).replaces).toBeNull();
    expect(scanPlan(addWaiting(state(), conn).computers, M, conn).replaces).toBeNull();
    const q = scanQuestion({ kind: 'new', replaces: M }, known, conn, list([], 'other', 'fresh'));
    expect(q.title).toBe('Add fresh?');
    expect(q.lines.join(' ')).toMatch(/my-box at this address has a new identity.*replaces/);
  });
  it('says so when a known computer would also lose https by moving', () => {
    const to = (secure: boolean) => scanQuestion({ kind: 'moved', replaces: null }, known, { ...conn, host: 'evil.example', secure }, list([])).lines.join(' ');
    expect(to(false)).toMatch(/https/);
    expect(to(true)).not.toMatch(/https/);
  });
  it('says plainly where a known computer will be reached from now on', () => {
    const q = scanQuestion({ kind: 'moved', replaces: null }, known, { ...conn, host: 'evil.example' }, list([row()], M, 'nice name'));
    expect(q.title).toBe(`my-box, so far at ${HOST}, will be reached at evil.example.`);
  });
  it('asks with the number of repos and the address, also for a computer without repos', () => {
    expect(scanQuestion({ kind: 'new', replaces: null }, [], conn, list([row(), row({ slug: 'b' })]))).toMatchObject({
      title: 'Add my-box?', lines: [`${HOST}:7307`, '2 repos'], button: 'Add',
    });
    expect(scanQuestion({ kind: 'new', replaces: null }, [], conn, list([])).lines[1]).toMatch(/^No repos yet\. Add one /);
  });
});

describe('takeList', () => {
  it('a new repo appears without a scan, and a removed one goes', () => {
    const before = state([], [computer()]);
    const more = takeList(before, M, list([row(), row({ slug: 'b', server_id: 'bbbb' })]), 5000)!.state;
    expect(servers(more).map(serverKey)).toEqual(['aaaa', 'bbbb']);
    expect(servers(takeList(more, M, list([row({ slug: 'b', server_id: 'bbbb' })]), 6000)!.state).map(serverKey)).toEqual(['bbbb']);
  });
  it('changes nothing when nothing changed, but keeps the time to the minute', () => {
    const before = state([], [computer()]);
    expect(takeList(before, M, list([row()]), 30_000)!.state).toBe(before);
    const later = takeList(before, M, list([row()]), 90_000)!.state.computers[0];
    expect(later.seenAt).toBe(90_000);
    expect(later.repos).toBe(before.computers[0].repos);
  });
  it('moves a single repo in once its repo is listed', () => {
    const before = state([single()], [computer({ repos: [] })]);
    expect(takeList(before, M, list([row()]), 5000)!.state.singles).toEqual([]);
  });
  it('an answer from another computer changes nothing', () => {
    expect(takeList(state([], [computer()]), M, list([], 'ffff'), 5000)).toBeNull();
  });
  it('a computer that let the phone in at last gets its real id and name', () => {
    const waiting = addWaiting(state([single()]), conn);
    expect(waiting.computers[0]).toMatchObject({ name: HOST, repos: [], seenAt: 0 });
    const got = takeList(waiting, waiting.computers[0].id, list([row()]), 5000)!;
    expect(got.id).toBe(M);
    expect(got.state.computers.map((c) => [c.id, c.name])).toEqual([[M, 'my-box']]);
    expect(got.state.singles).toEqual([]);
  });
  it('a computer scanned again while it waited is not listed twice', () => {
    expect(mergeComputer(addWaiting(state(), conn), computer()).computers).toEqual([computer()]);
  });
  it('a computer that waited cannot turn out to be a known one at another host', () => {
    const waiting = addWaiting(state([], [computer()]), { ...conn, host: 'evil.example' });
    expect(takeList(waiting, waiting.computers[1].id, list([row()]), 5000)).toBeNull();
  });
  it('waiting again at the same address keeps the computer and its repos', () => {
    const next = addWaiting(state([], [computer()]), { ...conn, token: 'fresh' });
    expect(next.computers).toEqual([computer({ conn: { ...conn, token: 'fresh' } })]);
  });
});

describe('listServers', () => {
  const two = [row(), row({ slug: 'copy' })];
  it('keeps the same objects while nothing changed', () => {
    const s = state([single({ host: 'elsewhere' }, 'x')], [computer()]);
    const first = servers(s);
    expect(servers({ ...s, computers: [{ ...s.computers[0], seenAt: 9 }] }, OPEN, first)).toBe(first);
    const stopped = servers(state(s.singles, [computer({ repos: [row({ state: 'stopped' })] })]), OPEN, first);
    expect(stopped[1]).not.toBe(first[1]);
    expect(stopped[1].conn).toBe(first[1].conn);
  });
  it('gives two copies of a folder keys of their own, which do not swap', () => {
    const first = servers(state([], [computer({ repos: two })]));
    expect(first.map(serverKey)).toEqual(['aaaa', `aaaa@${M}.copy`]);
    const swapped = servers(state([], [computer({ repos: [two[1], two[0]] })]), OPEN, first);
    expect(swapped.map((s) => [s.slug, serverKey(s)])).toEqual([['copy', `aaaa@${M}.copy`], ['my-app', 'aaaa']]);
    const alone = servers(state([], [computer({ repos: [two[1]] })]), OPEN, first);
    expect(serverKey(alone[0])).toBe(`aaaa@${M}.copy`);
  });
  it('hands the key of a moved single repo to the copy at its port', () => {
    const before = state([single({ port: 7318 })], [computer({ repos: [] })]);
    const next = takeList(before, M, list([row(), row({ slug: 'copy', port: 7318 })]), 5000)!.state;
    const after = servers(next, OPEN, servers(before));
    expect(after.find((s) => serverKey(s) === 'aaaa')?.slug).toBe('copy');
  });
  it('a single repo keeps its key even when the computer came first', () => {
    const first = servers(state([], [computer()]));
    expect(servers(state([single({ host: 'elsewhere' })], [computer()]), OPEN, first).map(serverKey))
      .toEqual(['aaaa', `aaaa@${M}.my-app`]);
  });
  it('lists a repo with an address that is not running, but not to be contacted', () => {
    const states = ['running', 'running_elsewhere', 'starting', 'stopped', 'failed', 'missing', 'not_set_up'] as const;
    const repos = states.map((s) => row({ slug: s, server_id: s, state: s }));
    expect(servers(state([], [computer({ repos })])).filter((s) => !s.off).map((s) => s.slug)).toEqual(['running', 'running_elsewhere']);
    expect(servers(state([], [computer({ repos: [row({ port: null })] })]))).toEqual([]);
  });
  it('no repo is contacted before the manager let the phone in', () => {
    const s = state([], [computer()]);
    expect(servers(s, {})[0].off).toBe(true);
    expect(servers(s, { [M]: { status: 'offline', open: true, lock: null } })[0].off).toBeUndefined();
    expect(servers(s, { [M]: { status: 'rejected', open: false, lock: null } })[0].off).toBe(true);
  });
});

describe('changedKeys', () => {
  it('a key that passes to another repo starts afresh, one that stops only loses its counts', () => {
    const s = state([], [computer({ repos: [row(), row({ slug: 'b', server_id: 'bbbb' })] })]);
    const before = servers(s);
    const taken = servers(state([single({ host: 'elsewhere' })], s.computers), OPEN, before);
    expect(changedKeys(before, taken)).toEqual({ gone: ['aaaa'], off: [] });
    const stopped = servers(state([], [computer({ repos: [row({ state: 'stopped' })] })]), OPEN, before);
    expect(changedKeys(before, stopped)).toEqual({ gone: ['bbbb'], off: ['aaaa'] });
    expect(changedKeys(before, before)).toEqual({ gone: [], off: [] });
  });
});

describe('nextAccess', () => {
  const was = (open: boolean): Access => ({ status: 'ok', open, lock: 'required' });
  it('opens on a list, and closes on a refusal', () => {
    expect(nextAccess(undefined, 'ok', 'none')).toEqual({ status: 'ok', open: true, lock: 'none' });
    expect(nextAccess(was(true), 'unauthorized')).toMatchObject({ status: 'rejected', open: false });
    expect(nextAccess(was(true), 'pending')).toMatchObject({ status: 'waiting', open: false });
    expect(nextAccess(was(true), 'denied')).toMatchObject({ status: 'denied', open: false });
  });
  it('an unreachable manager leaves its running repos in reach, but undoes no refusal', () => {
    expect(nextAccess(undefined, 'unreachable')).toMatchObject({ status: 'offline', open: true });
    expect(nextAccess({ ...was(true), missed: true }, 'unreachable')).toMatchObject({ status: 'offline', open: true });
    const refused = nextAccess(was(true), 'unauthorized');
    expect(nextAccess(refused, 'unreachable')).toMatchObject({ status: 'offline', open: false });
  });
  it('an odd answer changes nothing', () => {
    expect(nextAccess(was(true), 'other')).toEqual(was(true));
    expect(nextAccess(undefined, 'other')).toMatchObject({ status: 'offline', open: true });
  });
});

describe('what an answer may change', () => {
  const s = state([single({ host: 'elsewhere', device: undefined }, 'x')], [computer({ repos: [row(), row({ slug: 'b', server_id: 'bbbb', port: 7318 })] })]);
  const all = servers(s);
  it('only the manager sets the computer\'s secret, never a repo', () => {
    expect(keepDevice(s, all, s.computers[0].conn, 'minted')!.computers[0].conn.device).toBe('minted');
    expect(keepDevice(s, all, { ...conn, port: 7307 }, 'minted')!.computers[0].conn.device).toBe('minted');
    expect(keepDevice(s, all, all[1].conn, 'minted')).toBeNull();
    expect(keepDevice(s, all, { ...all[1].conn }, 'minted')).toBeNull();
    expect(keepDevice(s, all, all[0].conn, 'minted')!.singles[0].conn.device).toBe('minted');
  });
  it('a request sent with an older secret does not replace a newer one', () => {
    expect(keepDevice(s, all, { ...conn, device: 'older' }, 'minted')).toBeNull();
  });
  it('https is kept for the manager and never undone; a repo\'s scheme is the list\'s', () => {
    const plain = state([], [computer({ conn: { ...conn, secure: false }, repos: [row({ secure: false })] })]);
    const repos = servers(plain);
    expect(keepSecure(plain, repos, plain.computers[0].conn)!.computers[0].conn.secure).toBe(true);
    expect(keepSecure(plain, repos, repos[0].conn)).toBeNull();
    expect(keepSecure(s, all, conn)).toBeNull();
  });
  it('removing a computer leaves the others and the single repos', () => {
    expect(removeComputer(s, M)).toEqual({ singles: s.singles, computers: [] });
  });
});

describe('old secrets', () => {
  const old = [{ serverId: 'aaaa', secret: 's1', host: HOST.toUpperCase() }, { serverId: 'bbbb', secret: 's2', host: HOST }];
  const repos = [row(), row({ slug: 'b', server_id: 'bbbb', state: 'stopped' })];
  it('go to the same host only', () => {
    expect(secretsToSend(computer({ old: [{ ...old[0], host: '100.64.0.7' }] }), new Map())).toBeNull();
  });
  const none = new Map<string, boolean>();
  const after = (plan: ReturnType<typeof secretsToSend>) => new Map(plan!.shown.map((o) => [oldKey(o), plan!.done.includes(o)]));
  it('all go once, and only those of a running repo are done with', () => {
    const c = computer({ old, repos });
    const plan = secretsToSend(c, none);
    expect(plan).toEqual({ secrets: ['s1', 's2'], shown: old, done: [old[0]] });
    const rest = dropOld(state([], [c]), M, [old[0]]).computers[0];
    expect(rest.old).toEqual([old[1]]);
    expect(secretsToSend(rest, after(plan))).toBeNull();
  });
  it('go again when their repo is first seen running', () => {
    const c = computer({ old: [old[1]], repos });
    const sent = after(secretsToSend(c, none));
    const runs = { ...c, repos: [row({ slug: 'b', server_id: 'bbbb' })] };
    const again = secretsToSend(runs, sent);
    expect(again).toMatchObject({ secrets: ['s2'], done: [old[1]] });
    // Shown while it ran, and not accepted: once is enough for this launch.
    expect(secretsToSend(runs, after(again))).toBeNull();
  });
  it('are held back while their repo still runs an older eyeball', () => {
    for (const s of ['running', 'running_elsewhere'] as const) {
      const c = computer({ old, repos: [row(), row({ slug: 'b', server_id: 'bbbb', state: s, outdated: true })] });
      expect(secretsToSend(c, none)).toMatchObject({ secrets: ['s1'], shown: [old[0]] });
      expect(secretsToSend({ ...c, old: [old[1]] }, none)).toBeNull();
    }
  });
  it('one that two repos shared waits for both', () => {
    const shared = mergeComputer(
      state([single(), single({ port: 7318 }, 'bbbb')]),
      computer({ repos: [row(), row({ slug: 'b', server_id: 'bbbb', port: 7318, outdated: true })] }),
    ).computers[0];
    expect(shared.old.map((o) => [o.serverId, o.secret])).toEqual([['aaaa', 'old-secret'], ['bbbb', 'old-secret']]);
    expect(secretsToSend(shared, none)).toBeNull();
    const updated = { ...shared, repos: [row(), row({ slug: 'b', server_id: 'bbbb', port: 7318 })] };
    expect(secretsToSend(updated, none)).toMatchObject({ secrets: ['old-secret'], done: shared.old });
  });
  it('dropping what is not there keeps the state', () => {
    const s = state([], [computer({ buzzes: ['aaaa'] })]);
    expect(dropOld(s, 'gone', old)).toBe(s);
    expect(dropBuzz(s, 'gone', 'aaaa')).toBe(s);
    expect(dropBuzz(s, M, 'aaaa').computers[0].buzzes).toEqual([]);
  });
});

describe('unlockGroup', () => {
  const s = state([single({ port: 9000 }, 'lone'), single({ host: 'elsewhere' }, 'far')], [computer({ repos: [
    row(), row({ slug: 'b', server_id: 'bbbb', port: 7318, state: 'stopped' }), row({ slug: 'c', server_id: 'cccc', port: 7319, host: '100.64.0.7' }),
    row({ slug: 'd', server_id: 'dddd', port: 7320 }),
  ] })]);
  const all = servers(s);
  const by = (key: string) => all.find((x) => serverKey(x) === key)!;
  const off = { dddd: { status: 'offline' as const, pending: 0, first: null, items: [], room: 0, seenAt: 0 } };
  it('is the manager and every running repo of the computer, also one with its own address', () => {
    const g = unlockGroup(all, s.computers, off, by('cccc').conn);
    expect(g).toMatchObject({ host: HOST, label: `my-box · ${HOST}`, manager: s.computers[0].conn });
    expect(g.conns).toEqual([by('aaaa').conn, by('cccc').conn]);
    expect(unlockGroup(all, s.computers, off, { ...conn }).manager).toBe(s.computers[0].conn);
  });
  it('asks the repo that is wanted even if it was silent', () => {
    expect(unlockGroup(all, s.computers, off, by('dddd').conn).conns).toContain(by('dddd').conn);
  });
  it('a single repo unlocks the single repos of its host, never the computer\'s', () => {
    expect(unlockGroup(all, s.computers, {}, by('lone').conn)).toEqual({ host: HOST, label: HOST, manager: null, away: false, conns: [by('lone').conn] });
  });
  it('knows whether the manager is away', () => {
    const view = (status: 'ok' | 'offline') => s.computers.map((c) => ({ ...c, status }));
    expect(unlockGroup(all, view('offline'), off, by('cccc').conn).away).toBe(true);
    expect(unlockGroup(all, view('ok'), off, by('cccc').conn).away).toBe(false);
  });
});

describe('words', () => {
  it('a buzz means the computer\'s repo before a single one with the same id', () => {
    const all = servers(state([single({ host: 'elsewhere' })], [computer()]));
    expect(serverKey(serverOfBuzz(all, 'aaaa')!)).toBe(`aaaa@${M}.my-app`);
    expect(serverOfBuzz(all, 'nope')).toBeNull();
  });
  it('says what a computer needs', () => {
    const view = (status: Access['status'], over: Partial<Computer> = {}) => computerLine({ ...computer(over), status, terminalLock: null }, 200_000);
    expect(view('ok')).toBe('1 repo');
    expect(view('ok', { repos: [] })).toMatch(/^No repos yet/);
    expect(view('rejected')).toMatch(/^Scan its code again/);
    expect(view('waiting')).toMatch(/Allow it on the computer/);
    expect(view('offline')).toBe('Does not answer, last seen 3 minutes ago');
    expect(view('offline', { seenAt: 0 })).toBe('Does not answer');
  });
  it('says why a repo is not contacted', () => {
    expect(offLine('stopped', 'ok')).toBe('Stopped');
    expect(offLine('failed', 'offline')).toBe('Could not start');
    expect(offLine('running', 'rejected')).toMatch(/^Scan .* again/);
    expect(offLine('running', undefined)).toBe('Connecting…');
  });
});

it('one answer that is missing does not make a computer unreachable; a second in a row does', () => {
  const ok = nextAccess(undefined, 'ok', 'none');
  const once = nextAccess(ok, 'unreachable');
  expect(once).toMatchObject({ status: 'ok', open: true, lock: 'none' });
  expect(nextAccess(once, 'unreachable')).toMatchObject({ status: 'offline', open: true });
  expect(nextAccess(nextAccess(once, 'ok', 'none'), 'unreachable').status).toBe('ok');
});
