import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, appUrlOf, getConfig, isApiError, listTasks, listTerminalSessions, roleOf, rolesOf, terminalFlagsOf, type AgentSession, type TaskList } from './api';
import { startPolling } from './polling';
import { pollFailure } from './serverStatus';
import { useServers } from './ServersContext';
import { agentSessions, shouldPollSessions, type TerminalConfig } from './terminalSessions';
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
  roles: string[];
  /** The project's base_url, for opening a task's route. */
  appUrl: string;
  terminalFlags: { terminal: boolean; voice: boolean };
  /** Live sessions with a known agent inside; empty unless the owner may use the terminal. */
  agentSessions: AgentSession[];
  refresh: () => Promise<void>;
  markRejected: () => void;
}

const POLL_MS = 5000;

const QueueContext = createContext<QueueState | null>(null);

/** The queue of the server selected in ServersProvider. */
export function QueueProvider({ children }: { children: ReactNode }) {
  const { ready, selected, report, identify } = useServers();
  const conn = selected?.conn ?? null;
  const [list, setList] = useState<TaskList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState(false);
  const [access, setAccess] = useState<'pending' | 'denied' | null>(null);
  const [role, setRole] = useState<Role>('owner');
  const [roles, setRoles] = useState<string[]>([]);
  const [appUrl, setAppUrl] = useState('');
  const [terminalFlags, setTerminalFlags] = useState({ terminal: false, voice: false });
  const [agentSessionsList, setAgentSessionsState] = useState<AgentSession[]>([]);
  const [terminalCfg, setTerminalCfg] = useState<TerminalConfig | null>(null);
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
    if (!conn || inFlight.current) return;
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
  }, [conn, report]);

  // Polls on every screen, not just the queue: an open check has to notice
  // when a verdict given elsewhere takes it out of the queue.
  useEffect(() => {
    if (!conn) return;
    return startPolling(refresh, POLL_MS, AppState);
  }, [conn, refresh]);

  // Once per connection: the token's role does not change while it is held.
  // The declared app roles are read here too, so a roles edit on the server
  // shows up after reconnecting or restarting the app, which is acceptable
  // for a setting that rarely changes.
  useEffect(() => {
    setRole('owner');
    setRoles([]);
    setAppUrl('');
    setTerminalFlags({ terminal: false, voice: false });
    setTerminalCfg(null);
    // A phone the owner has not let in is told nothing: read again once it is.
    if (!conn || access) return;
    let live = true;
    getConfig(conn)
      .then((c) => {
        if (live && current.current === conn) {
          identify(conn, c);
          setRole(roleOf(c));
          setTerminalFlags(terminalFlagsOf(c));
          setTerminalCfg({ conn, role: roleOf(c), flags: terminalFlagsOf(c) });
          setRoles(rolesOf(c));
          setAppUrl(appUrlOf(c));
        }
      })
      .catch(() => {});
    return () => { live = false; };
  }, [conn, identify, access]);

  // Only the owner, and only with the terminal and voice on, has anything
  // to poll: the server refuses the sessions list to every other token.
  useEffect(() => {
    setAgentSessionsState([]);
    if (!conn || !shouldPollSessions(terminalCfg, conn)) return;
    let live = true;
    const tick = () => {
      listTerminalSessions(conn)
        .then((all) => { if (live && current.current === conn) setAgentSessionsState(agentSessions(all)); })
        .catch(() => {});
    };
    const stop = startPolling(tick, POLL_MS, AppState);
    return () => { live = false; stop(); };
  }, [conn, terminalCfg]);

  const markRejected = useCallback(() => {
    setRejected(true);
    if (conn) report(conn, { ok: false, kind: 'unauthorized' });
  }, [conn, report]);

  const value = useMemo(
    () => ({ ready, conn, list, error, rejected, access, role, roles, appUrl, terminalFlags, agentSessions: agentSessionsList, refresh, markRejected }),
    [ready, conn, list, error, rejected, access, role, roles, appUrl, terminalFlags, agentSessionsList, refresh, markRejected],
  );

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
