import { isApiError } from './api';
import { buzzesToDrop, dropBuzz, dropOld, nextAccess, oldKey, sameLogin, secretsToSend, takeList, type Access, type Computer, type RepoList, type State } from './computers';
import { pollFailure } from './serverStatus';
import type { Server } from './servers';
import type { Connection } from './types';

export interface SyncDeps {
  /** State and servers as they are now: they change while an answer is on its way. */
  state(): State;
  servers(): Server[];
  commit(next: State): void;
  /** Whether everything committed so far is on the phone. */
  stored(): Promise<boolean>;
  setAccess(id: string, change: (prev: Access | undefined) => Access): void;
  /** A computer that waited has said who it is. */
  renamed(from: string, to: string): void;
  now(): number;
  listRepos(conn: Connection): Promise<RepoList>;
  replaceDevices(conn: Connection, secrets: string[]): Promise<boolean>;
  /** Null when the person does not allow notifications. */
  pushToken(): Promise<string | null>;
  registerPush(conn: Connection, token: string): Promise<boolean>;
  unregisterPush(conn: Connection, token: string): Promise<void>;
}

/** How long to leave it when the push token could not be had. */
const TOKEN_RETRY_MS = 60_000;

/** Keeps the paired computers up to date with their managers, and settles what a scan leaves to be done:
 * dropping this phone's old devices, and one place for its buzzes instead of one per repo. */
export class ComputerSync {
  private asking = new Set<Connection>();
  private settling = new Set<string>();
  /** Old secrets shown this launch, by computer and `oldKey`, and whether their repo ran then. */
  private sent = new Map<string, Map<string, boolean>>();
  /** The push token each manager took this launch; null when it did not take it. */
  private registered = new Map<string, string | null>();
  /** When to ask the phone for its push token again. */
  private tokenAt = 0;
  /** Repos asked this launch to forget the phone: a failure waits for the next one. */
  private asked = new Set<string>();

  constructor(private deps: SyncDeps) {}

  /** Asks every manager for its list; settles when all have answered or failed. Never throws. */
  async poll(): Promise<void> {
    await Promise.all(this.deps.state().computers.map((c) => this.ask(c)));
  }

  /** Drops what is remembered about a removed computer. */
  forget(id: string): void {
    this.sent.delete(id);
    this.registered.delete(id);
    for (const key of [...this.asked]) if (key.startsWith(`${id} `)) this.asked.delete(key);
  }

  private find(id: string): Computer | undefined {
    return this.deps.state().computers.find((c) => c.id === id);
  }

  private async ask(asked: Computer): Promise<void> {
    if (this.asking.has(asked.conn)) return;
    this.asking.add(asked.conn);
    // Removed, scanned again or given a new token meanwhile: the answer is about something else.
    const current = () => {
      const now = this.find(asked.id);
      return now !== undefined && sameLogin(now.conn, asked.conn);
    };
    try {
      const list = await this.deps.listRepos(asked.conn);
      if (!current()) return;
      const taken = takeList(this.deps.state(), asked.id, list, this.deps.now());
      if (!taken) {
        this.deps.setAccess(asked.id, (prev) => nextAccess(prev, 'unauthorized'));
        return;
      }
      if (taken.state !== this.deps.state()) this.deps.commit(taken.state);
      if (taken.id !== asked.id) this.deps.renamed(asked.id, taken.id);
      this.deps.setAccess(taken.id, (prev) => nextAccess(prev, 'ok', list.machine.terminal_lock));
      void this.settle(taken.id);
    } catch (e) {
      if (!current()) return;
      const { kind } = pollFailure(e);
      // A phone turned away is no longer registered there, so it registers again once it is let in.
      if (kind === 'pending' || kind === 'denied' || kind === 'unauthorized') this.registered.delete(asked.id);
      this.deps.setAccess(asked.id, (prev) => nextAccess(prev, kind));
    } finally {
      this.asking.delete(asked.conn);
    }
  }

  private async settle(id: string): Promise<void> {
    if (this.settling.has(id)) return;
    this.settling.add(id);
    try {
      // Before the computer is stored, the old entries are all the next launch would have: they must go on working.
      if (!(await this.deps.stored())) return;
      await this.replaceOld(id);
      await this.moveBuzzes(id);
    } catch {
      // Out of reach: the next answer tries again.
    } finally {
      this.settling.delete(id);
    }
  }

  private async replaceOld(id: string): Promise<void> {
    const c = this.find(id);
    if (!c) return;
    const sent = this.sent.get(id) ?? new Map<string, boolean>();
    const plan = secretsToSend(c, sent);
    if (!plan) return;
    let replaced = false;
    try {
      replaced = await this.deps.replaceDevices(c.conn, plan.secrets);
    } catch (e) {
      if (isApiError(e, 'unreachable')) throw e;
      // Refused: asking every few seconds would change nothing.
    }
    if (!this.find(id)) return;
    this.sent.set(id, new Map([...sent, ...plan.shown.map((o) => [oldKey(o), plan.done.includes(o)] as const)]));
    if (!replaced) return;
    const next = dropOld(this.deps.state(), id, plan.done);
    if (next !== this.deps.state()) this.deps.commit(next);
  }

  private async moveBuzzes(id: string): Promise<void> {
    if (!this.registered.has(id)) {
      if (this.deps.now() < this.tokenAt) return;
      const token = await this.deps.pushToken();
      if (token === null) {
        this.tokenAt = this.deps.now() + TOKEN_RETRY_MS;
        return;
      }
      const c = this.find(id);
      if (!c) return;
      let taken = false;
      try {
        taken = await this.deps.registerPush(c.conn, token);
      } catch (e) {
        if (isApiError(e, 'unreachable')) throw e;
      }
      if (!this.find(id)) {
        if (taken) await this.deps.unregisterPush(c.conn, token);
        return;
      }
      this.registered.set(id, taken ? token : null);
    }
    const token = this.registered.get(id);
    const c = this.find(id);
    if (!token || !c) return;
    for (const row of buzzesToDrop(c)) {
      const key = `${id} ${row.slug}`;
      const server = this.deps.servers().find((s) => s.computer === id && s.slug === row.slug && !s.off);
      if (!server || this.asked.has(key)) continue;
      this.asked.add(key);
      try {
        await this.deps.unregisterPush(server.conn, token);
      } catch {
        continue;
      }
      const next = dropBuzz(this.deps.state(), id, row.server_id!);
      if (next !== this.deps.state()) this.deps.commit(next);
    }
  }
}
