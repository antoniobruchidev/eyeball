import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, isApiError, listTasks, type TaskList } from './api';
import { loadConnection, saveConnection } from './connection';
import { startPolling } from './polling';
import type { Connection } from './types';

interface QueueState {
  ready: boolean;
  conn: Connection | null;
  list: TaskList | null;
  error: string | null;
  rejected: boolean;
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
    () => ({ ready, conn, list, error, rejected, refresh, adopt, markRejected }),
    [ready, conn, list, error, rejected, refresh, adopt, markRejected],
  );

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
