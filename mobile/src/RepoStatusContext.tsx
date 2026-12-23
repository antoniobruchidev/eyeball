import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';
import { getChat, listTerminalSessions, ONLY_QUESTIONS, type AgentSession, type InboxItem, type Question } from './api';
import { overItems, readAsks as readAsksOf, type AskRead } from './ask';
import { forYou, type ForYou } from './forYou';
import { startPolling } from './polling';
import { repoStatuses, type RepoStatus } from './repoStatus';
import { useServers } from './ServersContext';
import { serverKey } from './servers';
import { useTerminalLock } from './TerminalLockContext';
import type { Connection } from './types';

const POLL_MS = 5000;
/** An Eyeball may be updated under a terminal that stays. */
const MUTE_MS = 300_000;

interface RepoStatusState {
  /** Every repo with an address, in the order of the Repos page. */
  statuses: RepoStatus[];
  lines: ForYou;
  /** Asks what runs in the terminals of these repos (null: all) until the returned function is called. Only a screen
   * in front that shows it does so: the other lists are polled all the time, this one is not. */
  watch(key: string | null): () => void;
  /** Asks now what Claude's questions are, wherever a notice of one waits. */
  readAsks(): void;
  /** The open chat of a terminal read these questions. */
  sawAsks(key: string, session: string, questions: Question[], at: number): void;
}

interface Asker { id: string; key: string; conn: Connection; session: string; items: InboxItem[]; token: string | undefined }

const Context = createContext<RepoStatusState | null>(null);

/** What the app knows of each repo, put together once for For you, Repos and the page of a repo. */
export function RepoStatusProvider({ children }: { children: ReactNode }) {
  const { servers, computers, summaries, roles, dismiss } = useServers();
  const { state: lock } = useTerminalLock();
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

  const [reads, setReads] = useState<Record<string, AskRead>>({});
  // The terminals with a notice in the inbox: only their questions are read, and only while a list shows them.
  const askers = statuses.flatMap((r): Asker[] => {
    const conn = servers.find((s) => serverKey(s) === r.key)?.conn;
    if (!conn || r.off || r.role !== 'owner' || r.status !== 'ok') return [];
    const notices = r.items.filter((i) => i.kind === 'permission' && i.session_id !== null);
    return [...new Set(notices.map((i) => i.session_id!))].map((session) => ({
      id: `${r.key} ${session}`, key: r.key, conn, session, items: notices.filter((i) => i.session_id === session), token: lock.tokenFor(conn),
    }));
  });
  const latest = useRef({ askers, dismiss, lock });
  latest.current = { askers, dismiss, lock };
  // When each notice came to this phone. A reading begun before that says nothing about it.
  const reached = useRef<Record<string, number>>({});
  useLayoutEffect(() => { for (const a of askers) for (const i of a.items) reached.current[i.id] ??= Date.now(); });
  const reading = useRef(new Set<string>());
  // Terminals that have gone, and those of an Eyeball that has no chat: when they said so.
  const mute = useRef(new Map<string, number>());

  const saw = useCallback((id: string, questions: Question[], at: number) => setReads((prev) => {
    const items = latest.current.askers.find((x) => x.id === id)?.items ?? [];
    if (questions.length === 0 && items.length === 0) return prev;
    return { ...prev, [id]: readAsksOf(prev[id], questions, items, at, reached.current) };
  }), []);
  const sawAsks = useCallback((key: string, session: string, questions: Question[], at: number) => saw(`${key} ${session}`, questions, at), [saw]);

  const readAsks = useCallback(() => {
    for (const a of latest.current.askers) {
      // One begun before the unlock does not stand in the way of one with it.
      const mine = `${a.id} ${a.token ?? ''}`;
      if (Date.now() - (mute.current.get(a.id) ?? -Infinity) < MUTE_MS || reading.current.has(mine)) continue;
      reading.current.add(mine);
      const at = Date.now();
      getChat(a.conn, a.session, ONLY_QUESTIONS, a.token).then((page) => {
        if (page === 'old' || page === 'gone') { mute.current.set(a.id, Date.now()); return; }
        // It shows the input to an unlock that holds, so this one ended.
        if (a.token !== undefined && page.questions.some((q) => q.input === null)) latest.current.lock.forget(a.conn, a.token);
        saw(a.id, page.questions, at);
      }, () => {}).finally(() => reading.current.delete(mine));
    }
  }, [saw]);
  const listed = watched.split(' ').includes('*');
  const waiting = askers.map((a) => `${a.id} ${a.token ? 'open' : 'locked'}`).join('\n');
  useEffect(() => (listed && waiting !== '' ? startPolling(readAsks, POLL_MS, AppState) : undefined), [listed, waiting, readAsks]);
  useEffect(() => {
    for (const a of latest.current.askers) for (const item of reads[a.id] ? overItems(reads[a.id]) : []) latest.current.dismiss(a.key, item);
  }, [reads]);

  const lines = useMemo(() => forYou(statuses, reads), [statuses, reads]);
  const value = useMemo(() => ({ statuses, lines, watch, readAsks, sawAsks }), [statuses, lines, watch, readAsks, sawAsks]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useRepoStatus(): RepoStatusState {
  const state = useContext(Context);
  if (!state) throw new Error('useRepoStatus must be used inside RepoStatusProvider');
  return state;
}
