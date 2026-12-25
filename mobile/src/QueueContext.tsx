import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, appUrlOf, getConfig, isApiError, listTasks, declarationOf, type TaskList } from './api';
import { keepChecks } from './drafts';
import type { Declaration } from './groups';
import { startPolling } from './polling';
import { serverKey } from './servers';
import { pollFailure, pollSuccess } from './serverStatus';
import { useServers } from './ServersContext';
import type { Connection } from './types';

interface QueueState {
  ready: boolean;
  conn: Connection | null;
  list: TaskList | null;
  error: string | null;
  rejected: boolean;
  /** The owner has not approved this phone yet, or has refused it; null while the server lets it in. */
  access: 'pending' | 'denied' | null;
  /** The tiers, roles and duties the repo declared. */
  declaration: Declaration;
  /** The project's base_url, for opening a task's route. */
  appUrl: string;
  refresh: () => Promise<void>;
  markRejected: () => void;
}

const NO_DECLARATION: Declaration = { tiers: [], roles: [], duties: {} };

type Answers = Pick<QueueState, 'list' | 'error' | 'rejected' | 'access' | 'declaration' | 'appUrl'>;
const NOTHING: Answers = { list: null, error: null, rejected: false, access: null, declaration: NO_DECLARATION, appUrl: '' };

const POLL_MS = 5000;

const QueueContext = createContext<QueueState | null>(null);

/** The queue of the server selected in ServersProvider. */
export function QueueProvider({ children }: { children: ReactNode }) {
  const { ready, selected, report, identify } = useServers();
  const conn = selected?.conn ?? null;
  const key = selected ? serverKey(selected) : null;
  // A repo that does not run, or whose computer has not let this phone in, is not asked anything.
  const off = selected?.off === true;
  // What one repo said must not show under the next, so it is kept with its connection.
  const [held, setHeld] = useState<{ conn: Connection | null; answers: Answers }>({ conn: null, answers: NOTHING });
  const answers = held.conn === conn ? held.answers : NOTHING;
  // Updated during render, so a reply landing after a tab switch already sees the new connection.
  const current = useRef<Connection | null>(conn);
  current.current = conn;
  // The read under way, and the one that waits for it.
  const running = useRef<Promise<void> | null>(null);
  const following = useRef<Promise<void> | null>(null);

  // Its config says whose token this is, and is read once. A failed read waits until the repo answers for its checks.
  const config = useRef<'unread' | 'asked' | 'read' | 'failed'>('unread');
  // One missing answer is often only a slow network: with a list on screen, the second in a row is said.
  const missed = useRef(true);

  const take = useCallback((change: Partial<Answers>) => {
    setHeld((prev) => ({ conn, answers: { ...(prev.conn === conn ? prev.answers : NOTHING), ...change } }));
  }, [conn]);

  // One that ran again may have another config.
  useEffect(() => {
    running.current = null;
    following.current = null;
    config.current = 'unread';
    missed.current = true;
  }, [conn, off]);

  // The declaration (tiers, roles, duties) is read here too, so an edit to it on the server
  // shows up after reconnecting or restarting the app, which is acceptable
  // for a setting that rarely changes.
  const readConfig = useCallback(() => {
    if (!conn) return;
    config.current = 'asked';
    getConfig(conn).then((c) => {
      if (current.current !== conn) return;
      config.current = 'read';
      identify(conn, c);
      take({ declaration: declarationOf(c), appUrl: appUrlOf(c) });
    }, () => { if (current.current === conn) config.current = 'failed'; });
  }, [conn, identify, take]);

  const read = useCallback(async () => {
    if (!conn) return;
    if (config.current === 'unread') readConfig();
    try {
      const next = await listTasks(conn);
      // A reply for a connection the user has since replaced is dropped.
      if (current.current !== conn) return;
      if (key !== null) keepChecks(key, next.tasks);
      missed.current = false;
      take({ list: next, error: null, access: null });
      report(conn, pollSuccess(next));
      if (config.current === 'failed') readConfig();
    } catch (e) {
      if (current.current !== conn) return;
      if (isApiError(e, 'unauthorized')) take({ rejected: true });
      else if (isApiError(e, 'pending') || isApiError(e, 'denied')) {
        // A phone the owner has not let in is told nothing: all is read again once it is.
        config.current = 'failed';
        take({ access: e.kind as 'pending' | 'denied', error: null, declaration: NO_DECLARATION, appUrl: '' });
      } else if (missed.current || !isApiError(e, 'unreachable')) take({ error: describeError(e) });
      missed.current = true;
      report(conn, pollFailure(e));
    }
  }, [conn, key, report, take, readConfig]);

  /** One read at a time: a tick finds the one before it still under way when the repo is slow. */
  const poll = useCallback((): Promise<void> => {
    if (off) return Promise.resolve();
    if (running.current) return running.current;
    const mine = read().finally(() => { if (running.current === mine) running.current = null; });
    running.current = mine;
    return mine;
  }, [off, read]);

  /** Settles with a list read from now on: one that is under way may be older than what was just done. */
  const refresh = useCallback((): Promise<void> => {
    if (!running.current) return poll();
    following.current ??= running.current.then(() => {
      // Another repo by now, or this one stopped.
      if (following.current !== mine) return undefined;
      following.current = null;
      return poll();
    });
    const mine = following.current;
    return mine;
  }, [poll]);

  // Polls on every screen, not just the queue: an open check has to notice
  // when a verdict given elsewhere takes it out of the queue.
  useEffect(() => {
    if (!conn || off) return;
    return startPolling(() => { void poll(); }, POLL_MS, AppState);
  }, [conn, off, poll]);

  const markRejected = useCallback(() => {
    take({ rejected: true });
    if (conn) report(conn, { ok: false, kind: 'unauthorized' });
  }, [conn, report, take]);

  const value = useMemo(() => ({ ready, conn, ...answers, refresh, markRejected }), [ready, conn, answers, refresh, markRejected]);

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
