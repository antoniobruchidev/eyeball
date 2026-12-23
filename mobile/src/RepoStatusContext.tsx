import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';
import { listTerminalSessions, type AgentSession } from './api';
import { forYou, type ForYou } from './forYou';
import { startPolling } from './polling';
import { repoStatuses, type RepoStatus } from './repoStatus';
import { useServers } from './ServersContext';
import { serverKey } from './servers';

const POLL_MS = 5000;

interface RepoStatusState {
  /** Every repo with an address, in the order of the Repos page. */
  statuses: RepoStatus[];
  lines: ForYou;
  /** Asks what runs in the terminals of these repos (null: all) until the returned function is called. Only a screen
   * in front that shows it does so: the other lists are polled all the time, this one is not. */
  watch(key: string | null): () => void;
}

const Context = createContext<RepoStatusState | null>(null);

/** What the app knows of each repo, put together once for For you, Repos and the page of a repo. */
export function RepoStatusProvider({ children }: { children: ReactNode }) {
  const { servers, computers, summaries, roles } = useServers();
  const [sessions, setSessions] = useState<Record<string, AgentSession[]>>({});
  const now = useRef({ servers, roles });
  now.current = { servers, roles };
  const watchers = useRef(new Set<{ key: string | null }>());
  const [watched, setWatched] = useState('');
  const asking = useRef(new Set<string>());

  const ask = useCallback(() => {
    const wanted = [...watchers.current].map((w) => w.key);
    for (const s of now.current.servers) {
      const key = serverKey(s);
      // An owner-only read, asked of owner servers alone.
      if (s.id === null || s.off || now.current.roles[key] !== 'owner') continue;
      if (asking.current.has(key) || !(wanted.includes(null) || wanted.includes(key))) continue;
      asking.current.add(key);
      listTerminalSessions(s.conn)
        // One that does not answer keeps what was known.
        .then((list) => setSessions((prev) => ({ ...prev, [key]: list })), () => {})
        .finally(() => asking.current.delete(key));
    }
  }, []);

  const watch = useCallback((key: string | null) => {
    const w = { key };
    const changed = () => setWatched([...new Set([...watchers.current].map((x) => x.key ?? '*'))].sort().join(' '));
    watchers.current.add(w);
    changed();
    return () => { watchers.current.delete(w); changed(); };
  }, []);

  // A repo whose role is just known, or that just started, is asked at once.
  const owners = servers.filter((s) => !s.off && roles[serverKey(s)] === 'owner').map(serverKey).join(' ');
  useEffect(() => (watched === '' ? undefined : startPolling(ask, POLL_MS, AppState)), [watched, owners, ask]);

  const statuses = useMemo(
    () => repoStatuses({ servers, computers, summaries, roles, sessions }), [servers, computers, summaries, roles, sessions],
  );
  const lines = useMemo(() => forYou(statuses), [statuses]);
  const value = useMemo(() => ({ statuses, lines, watch }), [statuses, lines, watch]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useRepoStatus(): RepoStatusState {
  const state = useContext(Context);
  if (!state) throw new Error('useRepoStatus must be used inside RepoStatusProvider');
  return state;
}
