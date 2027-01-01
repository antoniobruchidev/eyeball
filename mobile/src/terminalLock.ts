import type { AppStateStatus } from 'react-native';
import { isApiError, UnlockRefused, type Unlocked } from './api';
import { lanes } from './lanes';
import type { Connection } from './types';

export type UnlockResult =
  | { kind: 'ok' }
  | { kind: 'no_screen_lock' }
  | { kind: 'biometric_failed' }
  /** Nothing typed and nothing remembered: the sheet must ask for the password. */
  | { kind: 'need_password' }
  | { kind: 'wrong'; remaining: number | null }
  | { kind: 'locked_out' }
  | { kind: 'too_many' }
  | { kind: 'no_password' }
  | { kind: 'error'; message: string };

export interface LockDeps {
  authenticate(): Promise<boolean>;
  hasScreenLock(): Promise<boolean>;
  secure: {
    get(key: string): Promise<string | null>;
    set(key: string, value: string): Promise<void>;
    del(key: string): Promise<void>;
  };
  unlockServer(conn: Connection, password: string): Promise<Unlocked>;
  lockServer(conn: Connection, token: string): Promise<void>;
}

/** The SecureStore key for a host's remembered password (SecureStore keys allow only `[A-Za-z0-9._-]`). */
export function rememberKey(host: string): string {
  return `terminalpw_${host.replace(/[^A-Za-z0-9._-]/g, '_')}`;
}

const INTERRUPTED = { kind: 'error', message: 'The app went to the background; unlock again' } as const;

const LATE = 'The computer did not answer in time, and may have counted this as a try. Wait a moment, then try again.';

const messageOf = (e: unknown) => (e instanceof Error && !(e instanceof UnlockRefused) ? e.message : 'could not unlock');

const connKey = (c: Connection) => `${c.host}:${c.port}`;

/** A background that a prompt itself brings is no longer than this. */
const PROMPT_MS = 60_000;

/** Unlock tokens and the typed password live here, in memory, and nowhere else.
 * Only a ticked "Remember" writes the password to the secure store. */
export class TerminalLockState {
  private tokens = new Map<string, { conn: Connection } & Unlocked>();
  /** Since when the app is in the background. */
  private awaySince: number | null = null;
  private typed = new Map<string, string>();
  /** Counts system prompts in flight (biometric, and SecureStore reads and writes that ask for one). */
  private prompting = 0;
  /** Bumped whenever a background locks everything, so an unlock that was mid-flight knows it is stale. */
  private epoch = 0;
  /** Where the phone's lock was passed for a password that is now being typed. It ends with the unlock or a background. */
  private passed: { host: string; epoch: number } | null = null;
  private listeners = new Set<() => void>();

  constructor(private deps: LockDeps) {}

  tokenFor(conn: Connection): string | undefined {
    return this.tokens.get(connKey(conn))?.token;
  }

  isPrompting(): boolean {
    return this.prompting > 0;
  }

  /** Called after every change to the tokens, so a UI can re-read `tokenFor`. */
  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  private changed(): void {
    for (const l of this.listeners) l();
  }

  private async prompted<T>(fn: () => Promise<T>): Promise<T> {
    this.prompting += 1;
    try {
      return await fn();
    } finally {
      this.prompting -= 1;
    }
  }

  /** The phone's own lock, asked for once, and the password: typed now, still in memory, or remembered. Or why there
   * is none. The secure store asks for the lock itself where it holds one. */
  private async passwordFor(host: string, password: string | null, stale: () => boolean): Promise<{ pw: string; fromStore: boolean } | UnlockResult> {
    if (!(await this.deps.hasScreenLock())) return { kind: 'no_screen_lock' };
    if (stale()) return INTERRUPTED;
    const pw = password ?? this.typed.get(host) ?? null;
    if (pw === null) {
      let cancelled = false;
      const kept = await this.prompted(() => this.deps.secure.get(rememberKey(host))).catch((e) => {
        cancelled = e instanceof Error && /cancel/i.test(e.message);
        return null;
      });
      if (stale()) return INTERRUPTED;
      if (kept !== null) return { pw: kept, fromStore: true };
      if (cancelled) return { kind: 'biometric_failed' };
    }
    const passed = password !== null && this.passed?.host === host && this.passed.epoch === this.epoch;
    if (!passed) {
      this.passed = null;
      const authed = await this.prompted(() => this.deps.authenticate()).catch(() => false);
      if (!authed) return { kind: 'biometric_failed' };
      if (stale()) return INTERRUPTED;
    }
    if (pw !== null) return { pw, fromStore: false };
    this.passed = { host, epoch: this.epoch };
    return { kind: 'need_password' };
  }

  /** Unlocks one server. A token that arrives after a background is locked again, and `INTERRUPTED` returned. */
  private async open(conn: Connection, pw: string, stale: () => boolean): Promise<typeof INTERRUPTED | null> {
    const { token, backgroundMs } = await this.deps.unlockServer(conn, pw);
    if (stale()) {
      this.deps.lockServer(conn, token).catch(() => {});
      return INTERRUPTED;
    }
    this.tokens.set(connKey(conn), { conn, token, backgroundMs });
    return null;
  }

  /** What a failed unlock means; a refused password is not kept. */
  private async refused(host: string, e: unknown, fromStore: boolean): Promise<UnlockResult> {
    let result: UnlockResult = { kind: 'error', message: messageOf(e) };
    if (e instanceof UnlockRefused) {
      this.typed.delete(host);
      result = e.reason === 'wrong' ? { kind: 'wrong', remaining: e.remaining } : { kind: e.reason };
      if (e.reason === 'wrong' && fromStore) await this.deps.secure.del(rememberKey(host)).catch(() => {});
    }
    this.changed();
    return result;
  }

  /** Keeps the password that worked: in memory, and in the secure store if it was typed with "Remember" on. */
  private async keep(host: string, pw: string, typedNow: boolean, remember: boolean): Promise<void> {
    this.typed.set(host, pw);
    this.passed = null;
    if (typedNow) {
      if (remember) await this.prompted(() => this.deps.secure.set(rememberKey(host), pw)).catch(() => {});
      else await this.deps.secure.del(rememberKey(host)).catch(() => {});
    }
    this.changed();
  }

  private staleness(): () => boolean {
    const epoch = this.epoch;
    return () => this.epoch !== epoch;
  }

  /** One biometric check, then one unlock per connection on `host`. `password` null uses the typed or remembered one.
   * A background that lands mid-unlock wins: whatever the server issued after it is locked again and nothing is kept. */
  async unlockHost(host: string, conns: Connection[], password: string | null, remember: boolean): Promise<UnlockResult> {
    const stale = this.staleness();
    const got = await this.passwordFor(host, password, stale);
    if ('kind' in got) return got;
    for (const conn of conns.filter((c) => c.host === host)) {
      try {
        const interrupted = await this.open(conn, got.pw, stale);
        if (interrupted) return interrupted;
      } catch (e) {
        return this.refused(host, e, got.fromStore);
      }
    }
    await this.keep(host, got.pw, password !== null, remember);
    return stale() ? INTERRUPTED : { kind: 'ok' };
  }

  /** One biometric check, then the whole computer: the password belongs to its manager's host. The manager goes
   * first, or if it can't be reached the repos one by one, until one takes the password: so a wrong one costs one try
   * and not one per repo. No answer in time may have cost a try too, so that ends it, unless the manager is known to
   * be `away`. Then all other `repos` that are not open yet, where one that fails undoes nothing.
   * Not `ok` when the `wanted` one stayed locked. */
  async unlockComputer(manager: Connection, repos: Connection[], wanted: Connection, password: string | null, remember: boolean, away = false): Promise<UnlockResult> {
    const stale = this.staleness();
    const got = await this.passwordFor(manager.host, password, stale);
    if ('kind' in got) return got;
    const { pw } = got;
    const failed = new Map<string, unknown>();
    const left = [manager, ...repos.filter((c) => this.tokenFor(c) === undefined || connKey(c) === connKey(wanted))];
    let taken = false;
    let last: unknown = null;
    while (!taken && left.length > 0) {
      const conn = left.shift()!;
      try {
        const interrupted = await this.open(conn, pw, stale);
        if (interrupted) return interrupted;
        taken = true;
      } catch (e) {
        if (isApiError(e, 'unreachable') && e.timedOut && !away) return this.refused(manager.host, new Error(LATE), got.fromStore);
        // A manager that answers anything else vouches for no repo.
        if (e instanceof UnlockRefused || (conn === manager && !isApiError(e, 'unreachable'))) return this.refused(manager.host, e, got.fromStore);
        failed.set(connKey(conn), e);
        last = e;
      }
      if (stale()) return INTERRUPTED;
    }
    if (!taken) return this.refused(manager.host, last, got.fromStore);
    // A few at a time: those that had to wait their turn would run out of time, and stay locked.
    const run = lanes();
    await Promise.all(left.map((conn) => run(async () => { if (!stale()) await this.open(conn, pw, stale); }).catch((e) => { failed.set(connKey(conn), e); })));
    if (stale()) return INTERRUPTED;
    await this.keep(manager.host, pw, password !== null, remember);
    if (stale()) return INTERRUPTED;
    const missed = failed.get(connKey(wanted));
    return missed !== undefined ? { kind: 'error', message: messageOf(missed) } : { kind: 'ok' };
  }

  /** Background locks the terminal again: at once, or where the computer allows a while, on the return after it. The app
   * sleeps in between, so nothing can be locked then. An unlock under way ends in either case. `inactive` is Face ID or a control-centre pull, and Android reports `background`
   * while a system dialog is up, so neither counts while the biometric prompt is open. */
  onAppState(state: AppStateStatus): void {
    if (state === 'active' && this.awaySince !== null) {
      // A clock that was set back counts as too long.
      const away = Date.now() - this.awaySince;
      this.awaySince = null;
      this.lockAfter(away < 0 ? Infinity : away, true);
    }
    if (state !== 'background') return;
    // Also behind a prompt, which the owner can leave open and go away.
    this.awaySince ??= Date.now();
    if (this.prompting > 0) return;
    this.epoch += 1;
    this.lockAfter(0);
  }

  /** Locks what may not stay open after `away` ms in the background. A typed password stays only as long as its host.
   * `returned`: what locks at once has done so, unless a prompt was open, which takes a moment and no longer. */
  private lockAfter(away: number, returned = false): void {
    const over = [...this.tokens].filter(([, held]) => away >= (returned && held.backgroundMs === 0 ? PROMPT_MS : held.backgroundMs));
    if (returned && !over.length && away < PROMPT_MS) return;
    for (const [key, { conn, token }] of over) {
      this.tokens.delete(key);
      this.deps.lockServer(conn, token).catch(() => {});
    }
    const open = new Set([...this.tokens.values()].map(({ conn }) => conn.host));
    for (const host of [...this.typed.keys()]) if (!open.has(host)) this.typed.delete(host);
    if (over.length) this.changed();
  }

  /** The server ended this token (idle, restart, revoke): drop it so the UI asks again. With `token`, only that token
   * is dropped: one issued since (a fresh unlock that landed first) is kept. */
  forget(conn: Connection, token?: string): void {
    const k = connKey(conn);
    if (token !== undefined && this.tokens.get(k)?.token !== token) return;
    if (this.tokens.delete(k)) this.changed();
  }

  async forgetRemembered(host: string): Promise<void> {
    this.typed.delete(host);
    await this.deps.secure.del(rememberKey(host)).catch(() => {});
  }
}
