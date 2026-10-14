import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, appUrlOf, getConfig, isApiError, listTasks, listTerminalSessions, roleOf, rolesOf, terminalFlagsOf, type AgentSession, type TaskList } from './api';
import { loadConnection, saveConnection } from './connection';
import { startPolling } from './polling';
import { agentSessions, shouldPollSessions, type TerminalConfig } from './terminalSessions';
import type { Connection, Role } from './types';

interface QueueState {
  ready: boolean;
  conn: Connection | null;
  list: TaskList | null;
  error: string | null;
  rejected: boolean;
  role: Role;
  roles: string[];
  /** The project's base_url, for opening a task's route. */
  appUrl: string;
  terminalFlags: { terminal: boolean; voice: boolean };
  /** Live sessions with a known agent inside; empty unless the owner may use the terminal. */
  agentSessions: AgentSession[];
  refresh: () => Promise<void>;
  adopt: (conn: Connection, list: TaskList) => Promise<void>;
  markRejected: () => void;
}

const POLL_MS = 5000;

const QueueContext = createContext<QueueState | null>(null);

export function QueueProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [conn, setConn] = useState<Connection | null>(null);
  const [list, setList] = useState<TaskList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState(false);
  const [role, setRole] = useState<Role>('owner');
  const [roles, setRoles] = useState<string[]>([]);
  const [appUrl, setAppUrl] = useState('');
  const [terminalFlags, setTerminalFlags] = useState({ terminal: false, voice: false });
  const [agentSessionsList, setAgentSessionsState] = useState<AgentSession[]>([]);
  const [terminalCfg, setTerminalCfg] = useState<TerminalConfig | null>(null);
  const current = useRef<Connection | null>(null);
  const inFlight = useRef(false);

  useEffect(() => {
    loadConnection().then((saved) => {
      current.current = saved;
      setConn(saved);
      setReady(true);
    });
  }, []);

  const refresh = useCallback(async () => {
    if (!conn || inFlight.current) return;
    inFlight.current = true;
    try {
      const next = await listTasks(conn);
      // A reply for a connection the user has since replaced is dropped.
      if (current.current !== conn) return;
      setList(next);
      setError(null);
    } catch (e) {
      if (current.current !== conn) return;
      if (isApiError(e, 'unauthorized')) setRejected(true);
      else setError(describeError(e));
    } finally {
      inFlight.current = false;
    }
  }, [conn]);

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
    if (!conn) return;
    let live = true;
    getConfig(conn)
      .then((c) => {
        if (live && current.current === conn) {
          setRole(roleOf(c));
          setTerminalFlags(terminalFlagsOf(c));
          setTerminalCfg({ conn, role: roleOf(c), flags: terminalFlagsOf(c) });
          setRoles(rolesOf(c));
          setAppUrl(appUrlOf(c));
        }
      })
      .catch(() => {});
    return () => { live = false; };
  }, [conn]);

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

  const adopt = useCallback(async (next: Connection, nextList: TaskList) => {
    await saveConnection(next);
    current.current = next;
    setConn(next);
    setList(nextList);
    setError(null);
    setRejected(false);
  }, []);

  const markRejected = useCallback(() => setRejected(true), []);

  const value = useMemo(
    () => ({ ready, conn, list, error, rejected, role, roles, appUrl, terminalFlags, agentSessions: agentSessionsList, refresh, adopt, markRejected }),
    [ready, conn, list, error, rejected, role, roles, appUrl, terminalFlags, agentSessionsList, refresh, adopt, markRejected],
  );

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
