import { UnlockRefused } from './api';
import { rememberKey, TerminalLockState, type LockDeps } from './terminalLock';
import type { Connection } from './types';

const a1: Connection = { host: '10.0.0.2', port: 7317, token: 't', secure: false };
const a2: Connection = { host: '10.0.0.2', port: 7318, token: 't', secure: false };
const b: Connection = { host: '10.0.0.9', port: 7317, token: 't', secure: false };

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
    unlockServer: jest.fn(async (c: Connection) => `tok-${c.port}`),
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
    const { deps, state } = make({ unlockServer: jest.fn(() => new Promise<string>((r) => { issue = r; })) });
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
