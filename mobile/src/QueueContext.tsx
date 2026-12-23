import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, appUrlOf, getConfig, isApiError, listTasks, declarationOf, roleOf, type TaskList } from './api';
import type { Declaration } from './groups';
import { startPolling } from './polling';
import { pollFailure } from './serverStatus';
import { useServers } from './ServersContext';
import type { Connection, Role } from './types';

interface QueueState {
  ready: boolean;
  conn: Connection | null;
  list: TaskList | null;
  error: string | null;
  rejected: boolean;
  /** The owner has not approved this phone yet, or has refused it; null while the server lets it in. */
  access: 'pending' | 'denied' | null;
  role: Role;
  /** The tiers, roles and duties the repo declared. */
  declaration: Declaration;
  /** The project's base_url, for opening a task's route. */
  appUrl: string;
  refresh: () => Promise<void>;
  markRejected: () => void;
}

const NO_DECLARATION: Declaration = { tiers: [], roles: [], duties: {} };

const POLL_MS = 5000;
/** How long after a failed config read the next one: until it is read, nobody knows whose token this is. */
const CONFIG_RETRY_MS = 10_000;

const QueueContext = createContext<QueueState | null>(null);

/** The queue of the server selected in ServersProvider. */
export function QueueProvider({ children }: { children: ReactNode }) {
  const { ready, selected, report, identify } = useServers();
  const conn = selected?.conn ?? null;
  // A repo that does not run, or whose computer has not let this phone in, is not asked anything.
  const off = selected?.off === true;
  const [list, setList] = useState<TaskList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState(false);
  const [access, setAccess] = useState<'pending' | 'denied' | null>(null);
  const [role, setRole] = useState<Role>('owner');
  const [declaration, setDeclaration] = useState<Declaration>(NO_DECLARATION);
  const [appUrl, setAppUrl] = useState('');
  // Updated during render, so a reply landing after a tab switch already sees the new connection.
  const current = useRef<Connection | null>(conn);
  current.current = conn;
  const inFlight = useRef(false);

  // Another server's tasks, error or rejection must not show under this one.
  useEffect(() => {
    setList(null);
    setError(null);
    setRejected(false);
    setAccess(null);
    inFlight.current = false;
  }, [conn]);

  const refresh = useCallback(async () => {
    if (!conn || off || inFlight.current) return;
    inFlight.current = true;
    try {
      const next = await listTasks(conn);
      // A reply for a connection the user has since replaced is dropped.
      if (current.current !== conn) return;
      setList(next);
      setError(null);
      setAccess(null);
      report(conn, { ok: true, pending: next.tasks.length });
    } catch (e) {
      if (current.current !== conn) return;
      if (isApiError(e, 'unauthorized')) setRejected(true);
      else if (isApiError(e, 'pending') || isApiError(e, 'denied')) {
        setAccess(e.kind as 'pending' | 'denied');
        setError(null);
      } else setError(describeError(e));
      report(conn, pollFailure(e));
    } finally {
      if (current.current === conn) inFlight.current = false;
    }
  }, [conn, off, report]);

  // Polls on every screen, not just the queue: an open check has to notice
  // when a verdict given elsewhere takes it out of the queue.
  useEffect(() => {
    if (!conn || off) return;
    return startPolling(refresh, POLL_MS, AppState);
  }, [conn, off, refresh]);

  // Once per connection, or until it is read: the token's role does not change while it is held.
  // The declaration (tiers, roles, duties) is read here too, so an edit to it on the server
  // shows up after reconnecting or restarting the app, which is acceptable
  // for a setting that rarely changes.
  useEffect(() => {
    setRole('owner');
    setDeclaration(NO_DECLARATION);
    setAppUrl('');
    // A phone the owner has not let in is told nothing: read again once it is.
    if (!conn || off || access) return;
    let live = true;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const read = () => {
      getConfig(conn).then((c) => {
        if (!live || current.current !== conn) return;
        identify(conn, c);
        setRole(roleOf(c));
        setDeclaration(declarationOf(c));
        setAppUrl(appUrlOf(c));
      }, () => { if (live) retry = setTimeout(read, CONFIG_RETRY_MS); });
    };
    read();
    return () => { live = false; clearTimeout(retry); };
  }, [conn, off, identify, access]);

  const markRejected = useCallback(() => {
    setRejected(true);
    if (conn) report(conn, { ok: false, kind: 'unauthorized' });
  }, [conn, report]);

  const value = useMemo(
    () => ({ ready, conn, list, error, rejected, access, role, declaration, appUrl, refresh, markRejected }),
    [ready, conn, list, error, rejected, access, role, declaration, appUrl, refresh, markRejected],
  );

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
