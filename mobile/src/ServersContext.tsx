import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { getConfig, identityOf, listTasks } from './api';
import { startPolling } from './polling';
import { isCurrent, pollFailure, summarize, type PollResult, type ServerSummary } from './serverStatus';
import { adoptIdentity, forgetPrefs, loadServers, migratePrefs, removeServer, saveServers, upsertServer, type Server } from './servers';
import type { Connection } from './types';

interface ServersState {
  ready: boolean;
  servers: Server[];
  selected: Server | null;
  summaries: Record<string, ServerSummary>;
  select(id: string): void;
  add(s: Server & { id: string }): Promise<void>;
  remove(id: string): Promise<void>;
  /** The selected server's own poll, from QueueProvider; dropped unless `conn` is still a listed server's. */
  report(conn: Connection, result: PollResult): void;
  /** A config read for `conn`: a migrated (id-less) entry takes the server's identity from it. */
  identify(conn: Connection, config: unknown): void;
}

const POLL_MS = 5000;

const ServersContext = createContext<ServersState | null>(null);

/** Cleanup owed to a server once it leaves the list. */
async function afterRemoval(removed: Server & { id: string }): Promise<void> {
  await forgetPrefs(removed.id);
}

export function ServersProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [servers, setServers] = useState<Server[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [summaries, setSummaries] = useState<Record<string, ServerSummary>>({});
  // Refs mirror the state for async callbacks, which must see the list as it is now.
  const listRef = useRef<Server[]>([]);
  const selectedRef = useRef<Server | null>(null);
  // Bumped on every add and remove, so a poll begun before either is dropped.
  const generation = useRef(0);
  const saving = useRef<Promise<void>>(Promise.resolve());
  const polling = useRef(new Set<string>());

  const commit = useCallback((next: Server[]) => {
    listRef.current = next;
    setServers(next);
    const write = saving.current.then(() => saveServers(next)).catch(() => {});
    saving.current = write;
    return write;
  }, []);

  useEffect(() => {
    loadServers().then((list) => {
      listRef.current = list;
      setServers(list);
      setReady(true);
    });
  }, []);

  const selected = useMemo(
    () => servers.find((s) => s.id !== null && s.id === selectedId) ?? servers[0] ?? null,
    [servers, selectedId],
  );
  selectedRef.current = selected;

  const setSummary = useCallback((id: string, result: PollResult) => {
    setSummaries((prev) => ({ ...prev, [id]: summarize(prev[id], result) }));
  }, []);

  const identify = useCallback((conn: Connection, config: unknown) => {
    const identity = identityOf(config);
    if (!identity) return;
    const entry = listRef.current.find((s) => s.id === null && s.conn === conn);
    if (!entry) return;
    void (async () => {
      // Prefs move first, so the screens that key on the new id find them there.
      await migratePrefs(conn, identity.id).catch(() => {});
      const next = adoptIdentity(listRef.current, conn, identity.id, identity.project);
      if (next === listRef.current) return;
      if (selectedRef.current === entry) setSelectedId(identity.id);
      await commit(next);
    })();
  }, [commit]);

  const report = useCallback((conn: Connection, result: PollResult) => {
    const entry = listRef.current.find((s) => s.conn === conn);
    if (entry?.id) setSummary(entry.id, result);
  }, [setSummary]);

  // The other tabs: their task count, or their identity while a migrated entry has none.
  useEffect(() => {
    if (!ready) return;
    const pollOne = async (s: Server) => {
      const key = s.id ?? `${s.conn.host}:${s.conn.port}`;
      if (polling.current.has(key)) return;
      polling.current.add(key);
      const started = generation.current;
      try {
        if (s.id === null) {
          identify(s.conn, await getConfig(s.conn));
          return;
        }
        let result: PollResult;
        try {
          result = { ok: true, pending: (await listTasks(s.conn)).tasks.length };
        } catch (e) {
          result = pollFailure(e);
        }
        if (isCurrent(started, listRef.current, s.id, generation.current)) setSummary(s.id, result);
      } catch {
        // An unreachable migrated entry is asked again on the next tick.
      } finally {
        polling.current.delete(key);
      }
    };
    const tick = () => {
      // The selected tab is QueueProvider's: it polls, reports and identifies it.
      for (const s of listRef.current) if (s !== selectedRef.current) void pollOne(s);
    };
    return startPolling(tick, POLL_MS, AppState);
  }, [ready, identify, setSummary]);

  const select = useCallback((id: string) => setSelectedId(id), []);

  const add = useCallback(async (s: Server & { id: string }) => {
    generation.current += 1;
    setSummaries((prev) => {
      const { [s.id]: _dropped, ...rest } = prev;
      return rest;
    });
    await commit(upsertServer(listRef.current, s));
  }, [commit]);

  const remove = useCallback(async (id: string) => {
    const removed = listRef.current.find((s) => s.id === id);
    if (!removed) return;
    generation.current += 1;
    setSummaries((prev) => {
      const { [id]: _dropped, ...rest } = prev;
      return rest;
    });
    await commit(removeServer(listRef.current, id));
    await afterRemoval({ ...removed, id }).catch(() => {});
  }, [commit]);

  const value = useMemo(
    () => ({ ready, servers, selected, summaries, select, add, remove, report, identify }),
    [ready, servers, selected, summaries, select, add, remove, report, identify],
  );

  return <ServersContext.Provider value={value}>{children}</ServersContext.Provider>;
}

export function useServers(): ServersState {
  const state = useContext(ServersContext);
  if (!state) throw new Error('useServers must be used inside ServersProvider');
  return state;
}
