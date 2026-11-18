import type { AppStateStatus } from 'react-native';
import { UnlockRefused } from './api';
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
  unlockServer(conn: Connection, password: string): Promise<string>;
  lockServer(conn: Connection, token: string): Promise<void>;
}

/** The SecureStore key for a host's remembered password (SecureStore keys allow only `[A-Za-z0-9._-]`). */
export function rememberKey(host: string): string {
  return `terminalpw_${host.replace(/[^A-Za-z0-9._-]/g, '_')}`;
}

const connKey = (c: Connection) => `${c.host}:${c.port}`;

/** Unlock tokens and the typed password live here, in memory, and nowhere else.
 * Only a ticked "Remember" writes the password to the secure store. */
export class TerminalLockState {
  private tokens = new Map<string, { conn: Connection; token: string }>();
  private typed = new Map<string, string>();
  /** Counts system prompts in flight (biometric, and SecureStore reads and writes that ask for one). */
  private prompting = 0;
  /** Bumped whenever a background locks everything, so an unlock that was mid-flight knows it is stale. */
  private epoch = 0;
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

  /** One biometric check, then one unlock per connection on `host`. `password` null uses the typed or remembered one.
   * A background that lands mid-unlock wins: whatever the server issued after it is locked again and nothing is kept. */
  async unlockHost(host: string, conns: Connection[], password: string | null, remember: boolean): Promise<UnlockResult> {
    const epoch = this.epoch;
    const stale = () => this.epoch !== epoch;
    const interrupted: UnlockResult = { kind: 'error', message: 'The app went to the background; unlock again' };
    if (!(await this.deps.hasScreenLock())) return { kind: 'no_screen_lock' };
    if (stale()) return interrupted;
    const authed = await this.prompted(() => this.deps.authenticate()).catch(() => false);
    if (!authed) return { kind: 'biometric_failed' };
    if (stale()) return interrupted;

    const key = rememberKey(host);
    let fromStore = false;
    let pw = password;
    if (pw === null) pw = this.typed.get(host) ?? null;
    if (pw === null) {
      pw = await this.prompted(() => this.deps.secure.get(key)).catch(() => null);
      fromStore = pw !== null;
      if (stale()) return interrupted;
    }
    if (pw === null) return { kind: 'need_password' };

    for (const conn of conns.filter((c) => c.host === host)) {
      try {
        const token = await this.deps.unlockServer(conn, pw);
        if (stale()) {
          this.deps.lockServer(conn, token).catch(() => {});
          return interrupted;
        }
        this.tokens.set(connKey(conn), { conn, token });
      } catch (e) {
        if (e instanceof UnlockRefused) {
          this.typed.delete(host);
          if (e.reason === 'wrong') {
            if (fromStore) await this.deps.secure.del(key).catch(() => {});
            this.changed();
            return { kind: 'wrong', remaining: e.remaining };
          }
          this.changed();
          return { kind: e.reason };
        }
        this.changed();
        return { kind: 'error', message: e instanceof Error ? e.message : 'could not unlock' };
      }
    }
    this.typed.set(host, pw);
    if (password !== null) {
      if (remember) await this.prompted(() => this.deps.secure.set(key, pw)).catch(() => {});
      else await this.deps.secure.del(key).catch(() => {});
    }
    this.changed();
    return stale() ? interrupted : { kind: 'ok' };
  }

  /** Background locks the terminal again. `inactive` is Face ID or a control-centre pull, and Android reports `background`
   * while a system dialog is up, so neither counts while the biometric prompt is open. */
  onAppState(state: AppStateStatus): void {
    if (state !== 'background' || this.prompting > 0) return;
    this.epoch += 1;
    const held = [...this.tokens.values()];
    this.tokens.clear();
    this.typed.clear();
    for (const { conn, token } of held) this.deps.lockServer(conn, token).catch(() => {});
    if (held.length) this.changed();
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
