import { ApiError, UnlockRefused, type Unlocked } from './api';
import { rememberKey, TerminalLockState, type LockDeps } from './terminalLock';
import type { Connection } from './types';

const a1: Connection = { host: '10.0.0.2', port: 7317, token: 't', secure: false };
const a2: Connection = { host: '10.0.0.2', port: 7318, token: 't', secure: false };
const b: Connection = { host: '10.0.0.9', port: 7317, token: 't', secure: false };

const open = (token: string, backgroundMs = 0): Unlocked => ({ token, backgroundMs });

function make(over: Partial<LockDeps> = {}) {
  const store = new Map<string, string>();
  const deps = {
    authenticate: jest.fn<Promise<boolean>, []>(async () => true),
    hasScreenLock: jest.fn(async () => true),
    secure: {
      get: jest.fn(async (k: string) => store.get(k) ?? null),
      set: jest.fn(async (k: string, v: string) => { store.set(k, v); }),
      del: jest.fn(async (k: string) => { store.delete(k); }),
    },
    unlockServer: jest.fn(async (c: Connection) => open(`tok-${c.port}`)),
    lockServer: jest.fn(async () => {}),
    ...over,
  };
  return { deps, store, state: new TerminalLockState(deps) };
}

describe('rememberKey', () => {
  it('is SecureStore-safe', () => {
    expect(rememberKey('fd00::5')).toBe('terminalpw_fd00__5');
    expect(rememberKey('my host.lan')).toBe('terminalpw_my_host.lan');
  });
});

describe('TerminalLockState', () => {
  it('drops every token and typed password on background', async () => {
    const { deps, state } = make();
    await state.unlockHost(a1.host, [a1, a2], 'pw', false);
    expect(state.tokenFor(a1)).toBe('tok-7317');
    state.onAppState('background');
    expect(state.tokenFor(a1)).toBeUndefined();
    expect(state.tokenFor(a2)).toBeUndefined();
    expect(deps.lockServer).toHaveBeenCalledTimes(2);
    // The typed password is gone too: with nothing remembered, it asks again.
    await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
  });

  it('forget drops one conn token and tells subscribers', async () => {
    const { state } = make();
    await state.unlockHost(a1.host, [a1, a2], 'pw', false);
    const seen = jest.fn();
    state.subscribe(seen);
    state.forget(a1);
    expect(state.tokenFor(a1)).toBeUndefined();
    expect(state.tokenFor(a2)).toBe('tok-7318');
    expect(seen).toHaveBeenCalledTimes(1);
    state.forget(a1);
    expect(seen).toHaveBeenCalledTimes(1);
  });

  it('forget with a token drops only that token, keeping a fresher one', async () => {
    const { state } = make();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    const seen = jest.fn();
    state.subscribe(seen);
    state.forget(a1, 'stale');
    expect(state.tokenFor(a1)).toBe('tok-7317');
    expect(seen).not.toHaveBeenCalled();
    state.forget(a1, 'tok-7317');
    expect(state.tokenFor(a1)).toBeUndefined();
    expect(seen).toHaveBeenCalledTimes(1);
  });

  it('ignores background while prompting', async () => {
    let finish!: (ok: boolean) => void;
    const { state, deps } = make();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    (deps.authenticate as jest.Mock).mockImplementation(() => new Promise<boolean>((r) => { finish = r; }));
    const pending = state.unlockHost(a1.host, [a1], 'pw', false);
    await new Promise((r) => setImmediate(r));
    expect(state.isPrompting()).toBe(true);
    state.onAppState('background');
    expect(state.tokenFor(a1)).toBe('tok-7317');
    expect(deps.lockServer).not.toHaveBeenCalled();
    finish(true);
    await pending;
    expect(state.isPrompting()).toBe(false);
  });

  it('a background during a pending unlockServer leaves nothing unlocked and locks the late token', async () => {
    let issue!: (t: string) => void;
    const { deps, state } = make({ unlockServer: jest.fn(() => new Promise<Unlocked>((r) => { issue = (t) => r(open(t)); })) });
    const pending = state.unlockHost(a1.host, [a1], 'pw', true);
    await new Promise((r) => setImmediate(r));
    state.onAppState('background');
    issue('late');
    const result = await pending;
    expect(result.kind).toBe('error');
    expect(state.tokenFor(a1)).toBeUndefined();
    expect(deps.lockServer).toHaveBeenCalledWith(a1, 'late');
    expect(deps.secure.set).not.toHaveBeenCalled();
    await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
  });

  it('ignores background while a SecureStore read prompts', async () => {
    let release!: (v: string | null) => void;
    const { deps, state } = make();
    (deps.secure.get as jest.Mock).mockImplementation(() => new Promise((r) => { release = r; }));
    const pending = state.unlockHost(a1.host, [a1], null, false);
    await new Promise((r) => setImmediate(r));
    state.onAppState('background');
    release('saved');
    await expect(pending).resolves.toEqual({ kind: 'ok' });
    expect(state.tokenFor(a1)).toBe('tok-7317');
  });

  it('overlapping prompts keep the guard until the last one ends', async () => {
    const finish: Array<(ok: boolean) => void> = [];
    const { deps, state } = make();
    (deps.authenticate as jest.Mock).mockImplementation(() => new Promise<boolean>((r) => { finish.push(r); }));
    const p1 = state.unlockHost(a1.host, [a1], 'pw', false);
    const p2 = state.unlockHost(b.host, [b], 'pw', false);
    await new Promise((r) => setImmediate(r));
    finish[0](true);
    await p1;
    expect(state.isPrompting()).toBe(true);
    finish[1](true);
    await p2;
    expect(state.isPrompting()).toBe(false);
  });

  it('ignores inactive', async () => {
    const { deps, state } = make();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    state.onAppState('inactive');
    state.onAppState('active');
    expect(state.tokenFor(a1)).toBe('tok-7317');
    expect(deps.lockServer).not.toHaveBeenCalled();
  });

  it('refuses without a screen lock', async () => {
    const { deps, state } = make({ hasScreenLock: jest.fn(async () => false) });
    await expect(state.unlockHost(a1.host, [a1], 'pw', true)).resolves.toEqual({ kind: 'no_screen_lock' });
    expect(deps.authenticate).not.toHaveBeenCalled();
    expect(deps.unlockServer).not.toHaveBeenCalled();
  });

  it('biometric failure never sends the password', async () => {
    const { deps, state } = make({ authenticate: jest.fn(async () => false) });
    await expect(state.unlockHost(a1.host, [a1], 'pw', true)).resolves.toEqual({ kind: 'biometric_failed' });
    expect(deps.unlockServer).not.toHaveBeenCalled();
    expect(deps.secure.set).not.toHaveBeenCalled();
  });

  it('remember stores under rememberKey, and unticking deletes', async () => {
    const { deps, store, state } = make();
    await state.unlockHost(a1.host, [a1], 'pw', true);
    expect(deps.secure.set).toHaveBeenCalledWith(rememberKey(a1.host), 'pw');
    expect(store.get(rememberKey(a1.host))).toBe('pw');
    await state.unlockHost(a1.host, [a1], 'pw', false);
    expect(store.has(rememberKey(a1.host))).toBe(false);
  });

  it('never writes the password when remember is off', async () => {
    const { deps, state } = make();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    expect(deps.secure.set).not.toHaveBeenCalled();
  });

  it('one unlock covers all conns on the host', async () => {
    const { deps, state } = make();
    await expect(state.unlockHost(a1.host, [a1, a2, b], 'pw', false)).resolves.toEqual({ kind: 'ok' });
    expect(deps.unlockServer).toHaveBeenCalledTimes(2);
    expect(deps.authenticate).toHaveBeenCalledTimes(1);
    expect(state.tokenFor(b)).toBeUndefined();
  });

  it('uses the remembered password when none is typed', async () => {
    const { deps, store, state } = make();
    store.set(rememberKey(a1.host), 'saved');
    await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'ok' });
    expect(deps.unlockServer).toHaveBeenCalledWith(a1, 'saved');
  });

  describe('the fingerprint is asked for once', () => {
    it('reading the remembered password asks for it, so the app does not', async () => {
      const { deps, store, state } = make();
      store.set(rememberKey(a1.host), 'pw');
      await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'ok' });
      expect(deps.secure.get).toHaveBeenCalledTimes(1);
      expect(deps.authenticate).not.toHaveBeenCalled();
    });

    it('typing the password it opened the field for asks no second time, but a background in between does', async () => {
      const { deps, state } = make();
      await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
      await expect(state.unlockHost(a1.host, [a1], 'pw', false)).resolves.toEqual({ kind: 'ok' });
      expect(deps.authenticate).toHaveBeenCalledTimes(1);
      await expect(state.unlockHost(a1.host, [a1], 'pw', false)).resolves.toEqual({ kind: 'ok' });
      expect(deps.authenticate).toHaveBeenCalledTimes(2);

      state.onAppState('background');
      await state.unlockHost(a1.host, [a1], null, false);
      state.onAppState('background');
      await state.unlockHost(a1.host, [a1], 'pw', false);
      expect(deps.authenticate).toHaveBeenCalledTimes(4);
    });

    it('nor after a wrong one; it holds for that computer only', async () => {
      const unlockServer = jest.fn(async (c: Connection, pw: string) => { if (pw !== 'pw') throw new UnlockRefused('wrong', 4); return open(`tok-${c.port}`); });
      const { deps, state } = make({ unlockServer });
      await state.unlockHost(a1.host, [a1], null, false);
      await expect(state.unlockHost(a1.host, [a1], 'px', false)).resolves.toMatchObject({ kind: 'wrong' });
      await expect(state.unlockHost(a1.host, [a1], 'pw', false)).resolves.toEqual({ kind: 'ok' });
      expect(deps.authenticate).toHaveBeenCalledTimes(1);
      await state.unlockHost(a1.host, [a1], null, false);
      await state.unlockHost(b.host, [b], 'pw', false);
      expect(deps.authenticate).toHaveBeenCalledTimes(3);
    });

    it('one that was cancelled is not asked again at once', async () => {
      const { deps, state } = make();
      (deps.secure.get as jest.Mock).mockRejectedValue(new Error('User canceled the authentication'));
      await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'biometric_failed' });
      expect(deps.authenticate).not.toHaveBeenCalled();
      expect(deps.unlockServer).not.toHaveBeenCalled();
    });

    it('a store that cannot be read leaves typing the password', async () => {
      const { deps, state } = make();
      (deps.secure.get as jest.Mock).mockRejectedValue(new Error('Could not decrypt'));
      await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
      await expect(state.unlockHost(a1.host, [a1], 'pw', false)).resolves.toEqual({ kind: 'ok' });
      expect(deps.authenticate).toHaveBeenCalledTimes(1);
    });
  });

  it('rejected remembered password is deleted', async () => {
    const { store, state } = make({ unlockServer: jest.fn(async () => { throw new UnlockRefused('wrong', 2); }) });
    store.set(rememberKey(a1.host), 'old');
    await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'wrong', remaining: 2 });
    expect(store.has(rememberKey(a1.host))).toBe(false);
  });

  it('a wrong typed password keeps the remembered one and stores nothing', async () => {
    const { deps, store, state } = make({ unlockServer: jest.fn(async () => { throw new UnlockRefused('wrong', 1); }) });
    store.set(rememberKey(a1.host), 'saved');
    await state.unlockHost(a1.host, [a1], 'typo', true);
    expect(store.get(rememberKey(a1.host))).toBe('saved');
    expect(deps.secure.set).not.toHaveBeenCalled();
  });

  it('reports a lock-out and asks for a password when none is known', async () => {
    const out = make({ unlockServer: jest.fn(async () => { throw new UnlockRefused('locked_out'); }) });
    await expect(out.state.unlockHost(a1.host, [a1], 'pw', false)).resolves.toEqual({ kind: 'locked_out' });
    const none = make();
    await expect(none.state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
  });

  it('forgetRemembered deletes the stored password', async () => {
    const { store, state } = make();
    store.set(rememberKey(a1.host), 'saved');
    await state.forgetRemembered(a1.host);
    expect(store.size).toBe(0);
  });
});

describe('a whole computer', () => {
  const manager: Connection = { host: '10.0.0.2', port: 7307, token: 't', secure: false };
  const far: Connection = { host: '100.64.0.7', port: 7319, token: 't', secure: false };
  const silent = () => new ApiError('unreachable', "Can't reach 10.0.0.2:7318");
  const answers = (by: Record<number, unknown>) => jest.fn(async (c: Connection, _pw: string) => {
    const a = by[c.port];
    if (a instanceof Error) throw a;
    return open(`tok-${c.port}`);
  });

  it('one password opens the manager first, then every running repo, also one with its own address', async () => {
    const { deps, state } = make();
    await expect(state.unlockComputer(manager, [a1, a2, far], a1, 'pw', false)).resolves.toEqual({ kind: 'ok' });
    expect((deps.unlockServer as jest.Mock).mock.calls.map(([c]) => c.port)).toEqual([7307, 7317, 7318, 7319]);
    expect([manager, a1, a2, far].map((c) => state.tokenFor(c))).toEqual(['tok-7307', 'tok-7317', 'tok-7318', 'tok-7319']);
    expect(deps.authenticate).toHaveBeenCalledTimes(1);
  });
  it('a silent repo is skipped and undoes nothing', async () => {
    const { state } = make({ unlockServer: answers({ 7318: silent() }) });
    await expect(state.unlockComputer(manager, [a2, a1], a1, 'pw', false)).resolves.toEqual({ kind: 'ok' });
    expect(state.tokenFor(a1)).toBe('tok-7317');
    expect(state.tokenFor(a2)).toBeUndefined();
  });
  it('says so when it is the wanted repo that is silent, and keeps the rest open', async () => {
    const { state } = make({ unlockServer: answers({ 7318: silent() }) });
    await expect(state.unlockComputer(manager, [a1, a2], a2, 'pw', false)).resolves.toEqual({ kind: 'error', message: "Can't reach 10.0.0.2:7318" });
    expect(state.tokenFor(a1)).toBe('tok-7317');
  });
  it('says so when it is the manager that is wanted and away', async () => {
    const { state } = make({ unlockServer: answers({ 7307: silent() }) });
    expect((await state.unlockComputer(manager, [a1], manager, 'pw', false)).kind).toBe('error');
    expect(state.tokenFor(a1)).toBe('tok-7317');
  });
  it('a wrong password costs one try, not one per repo', async () => {
    const unlockServer = jest.fn(async () => { throw new UnlockRefused('wrong', 3); });
    const { state } = make({ unlockServer });
    await expect(state.unlockComputer(manager, [a1, a2], a1, 'typo', false)).resolves.toEqual({ kind: 'wrong', remaining: 3 });
    expect(unlockServer).toHaveBeenCalledTimes(1);
  });
  it('with the manager away the repos that answer open, and a wrong password still costs one try', async () => {
    const away = make({ unlockServer: answers({ 7307: silent(), 7317: silent() }) });
    await expect(away.state.unlockComputer(manager, [a1, a2, far], a2, 'pw', false)).resolves.toEqual({ kind: 'ok' });
    expect([a1, a2, far].map((c) => away.state.tokenFor(c))).toEqual([undefined, 'tok-7318', 'tok-7319']);
    const unlockServer = answers({ 7307: silent(), 7317: new UnlockRefused('wrong', 2) });
    const wrong = make({ unlockServer });
    await expect(wrong.state.unlockComputer(manager, [a1, a2, far], a1, 'typo', false)).resolves.toEqual({ kind: 'wrong', remaining: 2 });
    expect(unlockServer).toHaveBeenCalledTimes(2);
  });
  it('a manager that does not answer in time may have counted the try, so no repo is tried', async () => {
    const late = Object.assign(new ApiError('unreachable', "Can't reach"), { timedOut: true });
    const unlockServer = answers({ 7307: late, 7317: new UnlockRefused('wrong', 2) });
    const { state } = make({ unlockServer });
    const result = await state.unlockComputer(manager, [a1, a2], a1, 'pw', false);
    expect(result).toMatchObject({ kind: 'error', message: expect.stringMatching(/did not answer in time.*try again/i) });
    expect(unlockServer).toHaveBeenCalledTimes(1);
    // One that is known to be away is passed over.
    const away = make({ unlockServer: answers({ 7307: late }) });
    await expect(away.state.unlockComputer(manager, [a1], a1, 'pw', false, true)).resolves.toEqual({ kind: 'ok' });
  });
  it('nor when the manager answers with a fault', async () => {
    const unlockServer = answers({ 7307: new ApiError('server', 'Server error (HTTP 500)') });
    const { state } = make({ unlockServer });
    expect((await state.unlockComputer(manager, [a1], a1, 'pw', false)).kind).toBe('error');
    expect(unlockServer).toHaveBeenCalledTimes(1);
  });
  it('a phone that is turned away keeps its remembered password', async () => {
    const { state, store } = make({ unlockServer: answers({ 7307: new ApiError('pending', 'Waiting for approval') }) });
    store.set(rememberKey(manager.host), 'pw');
    await expect(state.unlockComputer(manager, [a1], a1, null, false)).resolves.toEqual({ kind: 'error', message: 'Waiting for approval' });
    expect(store.get(rememberKey(manager.host))).toBe('pw');
  });
  it('sends the password to no repo when the manager refuses the phone', async () => {
    const unlockServer = answers({ 7307: new ApiError('unauthorized', 'Token rejected') });
    const { state } = make({ unlockServer });
    await expect(state.unlockComputer(manager, [a1], a1, 'pw', false)).resolves.toEqual({ kind: 'error', message: 'Token rejected' });
    expect(unlockServer).toHaveBeenCalledTimes(1);
  });
  it('a repo that refuses what the manager took does not undo the rest', async () => {
    const { state, store } = make({ unlockServer: answers({ 7318: new UnlockRefused('wrong', 1) }) });
    await expect(state.unlockComputer(manager, [a1, a2], a1, 'pw', true)).resolves.toEqual({ kind: 'ok' });
    expect(store.get(rememberKey(manager.host))).toBe('pw');
  });
  it('a repo started later opens by the phone\'s own lock, with the password still in memory', async () => {
    const { deps, state } = make();
    await state.unlockComputer(manager, [a1], a1, 'pw', false);
    await expect(state.unlockComputer(manager, [a1, a2], a2, null, false)).resolves.toEqual({ kind: 'ok' });
    expect(deps.authenticate).toHaveBeenCalledTimes(2);
    expect(state.tokenFor(a2)).toBe('tok-7318');
    // What is open already is not opened again.
    expect((deps.unlockServer as jest.Mock).mock.calls.map(([c]) => c.port)).toEqual([7307, 7317, 7307, 7318]);
  });
  it('a background while the repos open locks all of them again', async () => {
    const held: Array<() => void> = [];
    const { deps, state } = make({
      unlockServer: jest.fn((c: Connection) => (c.port === 7307 ? Promise.resolve(open('m')) : new Promise<Unlocked>((r) => { held.push(() => r(open(`late-${c.port}`))); }))),
    });
    const pending = state.unlockComputer(manager, [a1, a2], a1, 'pw', true);
    await new Promise((r) => setImmediate(r));
    state.onAppState('background');
    held.forEach((r) => r());
    expect((await pending).kind).toBe('error');
    expect([manager, a1, a2].map((c) => state.tokenFor(c))).toEqual([undefined, undefined, undefined]);
    expect((deps.lockServer as jest.Mock).mock.calls.map(([, t]) => t).sort()).toEqual(['late-7317', 'late-7318', 'm']);
    expect(deps.secure.set).not.toHaveBeenCalled();
  });
});

describe('a while in the background', () => {
  const MIN = 60_000;
  let now: jest.SpyInstance;
  beforeEach(() => { now = jest.spyOn(Date, 'now').mockReturnValue(1_000_000); });
  afterEach(() => now.mockRestore());
  const long = () => make({ unlockServer: jest.fn(async (c: Connection) => open(`tok-${c.port}`, c === b ? 0 : 30 * MIN)) });
  const away = (state: TerminalLockState, ms: number) => {
    state.onAppState('background');
    now.mockReturnValue(Date.now() + ms);
    state.onAppState('active');
  };

  it('stays unlocked where the computer allows it, and locks after that', async () => {
    const { deps, state } = long();
    await state.unlockHost(a1.host, [a1, a2], 'pw', false);
    away(state, 30 * MIN - 1);
    expect(state.tokenFor(a1)).toBe('tok-7317');
    expect(deps.lockServer).not.toHaveBeenCalled();
    const seen = jest.fn();
    state.subscribe(seen);
    away(state, 30 * MIN);
    expect([state.tokenFor(a1), state.tokenFor(a2)]).toEqual([undefined, undefined]);
    expect(deps.lockServer).toHaveBeenCalledTimes(2);
    expect(seen).toHaveBeenCalledTimes(1);
    await expect(state.unlockHost(a1.host, [a1], null, false)).resolves.toEqual({ kind: 'need_password' });
  });

  it('counts from the first background, and anew after each return', async () => {
    const { state } = long();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    away(state, 20 * MIN);
    away(state, 20 * MIN);
    expect(state.tokenFor(a1)).toBe('tok-7317');
    state.onAppState('background');
    now.mockReturnValue(Date.now() + 20 * MIN);
    away(state, 20 * MIN);
    expect(state.tokenFor(a1)).toBeUndefined();
  });

  it('a computer that does not allow it locks at once, beside one that does', async () => {
    const { deps, state } = long();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    await state.unlockHost(b.host, [b], 'pw', false);
    state.onAppState('background');
    expect([state.tokenFor(a1), state.tokenFor(b)]).toEqual(['tok-7317', undefined]);
    expect(deps.lockServer).toHaveBeenCalledTimes(1);
    await expect(state.unlockHost(b.host, [b], null, false)).resolves.toEqual({ kind: 'need_password' });
  });

  it('counts also when the app is left behind a prompt', async () => {
    let saved!: () => void;
    const { deps, state } = long();
    (deps.secure.set as jest.Mock).mockImplementation(() => new Promise<void>((r) => { saved = r; }));
    const pending = state.unlockHost(a1.host, [a1], 'pw', true);
    await new Promise((r) => setImmediate(r));
    expect(state.isPrompting()).toBe(true);
    away(state, 5 * 60 * MIN);
    saved();
    await pending;
    expect(state.tokenFor(a1)).toBeUndefined();
  });

  it('a prompt does not keep open what locks at once, when the app is left behind it', async () => {
    let answered!: (v: boolean) => void;
    const { deps, state } = long();
    await state.unlockHost(b.host, [b], 'pw', false);
    (deps.authenticate as jest.Mock).mockImplementation(() => new Promise<boolean>((r) => { answered = r; }));
    const pending = state.unlockHost(a1.host, [a1], 'pw', false);
    await new Promise((r) => setImmediate(r));
    away(state, 20_000);
    expect(state.tokenFor(b)).toBe(`tok-${b.port}`);
    away(state, 2 * MIN);
    expect(state.tokenFor(b)).toBeUndefined();
    answered(false);
    await pending;
  });

  it('a clock that was set back locks', async () => {
    const { state } = long();
    await state.unlockHost(a1.host, [a1], 'pw', false);
    away(state, -5 * MIN);
    expect(state.tokenFor(a1)).toBeUndefined();
  });
});
