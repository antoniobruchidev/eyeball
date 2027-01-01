import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';
import { listChats, openQuestions, type ChatRow } from './agentChatApi';
import { isChatId } from './agentChats';
import { getChat, isApiError, listTerminalSessions, ONLY_QUESTIONS, type AgentSession, type InboxItem, type Question } from './api';
import { readAsks as readAsksOf, type AskRead } from './ask';
import { forYou, type ChatRead, type ForYou } from './forYou';
import { lanesTo } from './lanes';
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
  /** Asks what runs in the terminals and chats of these repos (null: all) until the returned function is called. Only
   * a screen in front that shows it does so: the other lists are polled all the time, this one is not. */
  watch(key: string | null): () => void;
  /** Asks now what the agents' questions are, wherever a notice of one waits. */
  readAsks(): void;
  /** The open chat of a terminal read these questions. */
  sawAsks(key: string, session: string, questions: Question[], at: number): void;
}

interface Asker { id: string; key: string; conn: Connection; session: string; items: InboxItem[]; token: string | undefined }

const Context = createContext<RepoStatusState | null>(null);

/** What the app knows of each repo, put together once for For you, Repos and the page of a repo. */
export function RepoStatusProvider({ children }: { children: ReactNode }) {
  const { servers, computers, summaries, roles } = useServers();
  const { state: lock } = useTerminalLock();
  const [sessions, setSessions] = useState<Record<string, AgentSession[]>>({});
  // With the unlock they were read under, which their titles need.
  const [chats, setChats] = useState<Record<string, { rows: ChatRow[]; token: string | undefined }>>({});
  const now = useRef({ servers, roles, lock });
  now.current = { servers, roles, lock };
  const watchers = useRef(new Set<{ key: string | null }>());
  const [watched, setWatched] = useState('');
  const asking = useRef(new Set<string>());

  const ask = useCallback(() => {
    const wanted = [...watchers.current].map((w) => w.key);
    for (const s of now.current.servers) {
      const key = serverKey(s);
      // An owner-only read, asked of owner servers alone.
      if (s.id === null || s.off || now.current.roles[key] !== 'owner') continue;
      if (!(wanted.includes(null) || wanted.includes(key))) continue;
      // Each read on its own, so that one failing does not hold up the other. One that does not answer keeps what was known.
      const once = (what: string, run: () => Promise<void>) => {
        if (asking.current.has(what)) return;
        asking.current.add(what);
        lanesTo(s.conn.host)(run).catch(() => {}).finally(() => asking.current.delete(what));
      };
      once(key, async () => {
        const list = await listTerminalSessions(s.conn);
        setSessions((prev) => ({ ...prev, [key]: list }));
      });
      once(`${key} chats`, async () => {
        const token = now.current.lock.tokenFor(s.conn);
        const rows = await listChats(s.conn, token);
        setChats((prev) => ({ ...prev, [key]: { rows, token } }));
      });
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

  // With the lock what was read under the unlock goes.
  const unlocked = servers.filter((s) => lock.tokenFor(s.conn) !== undefined).map(serverKey).join(' ');
  const statuses = useMemo(() => {
    const open = new Set(unlocked.split(' '));
    const shown = Object.fromEntries(Object.entries(chats).map(([key, { rows, token }]) => [key, token === undefined || open.has(key)
      ? rows : rows.map((r): ChatRow => ({ ...r, title: null, reason: null, models: [], background: [], handoffs: [] }))]));
    return repoStatuses({ servers, computers, summaries, roles, sessions, chats: shown });
  }, [servers, computers, summaries, roles, sessions, chats, unlocked]);

  const [reads, setReads] = useState<Record<string, AskRead>>({});
  const [chatReads, setChatReads] = useState<Record<string, ChatRead & { token: string }>>({});
  // The terminals and chats with a notice in the inbox: only their questions are read, and only while a list shows them.
  const askers = statuses.flatMap((r): Asker[] => {
    const conn = servers.find((s) => serverKey(s) === r.key)?.conn;
    if (!conn || r.off || r.role !== 'owner' || r.status !== 'ok') return [];
    const notices = r.items.filter((i) => i.kind === 'permission' && i.session_id !== null);
    return [...new Set(notices.map((i) => i.session_id!))].map((session) => ({
      id: `${r.key} ${session}`, key: r.key, conn, session, items: notices.filter((i) => i.session_id === session), token: lock.tokenFor(conn),
    }));
  });
  const latest = useRef({ askers, lock });
  latest.current = { askers, lock };
  const reading = useRef(new Set<string>());
  // Terminals and chats that have gone, and terminals of an Eyeball that has no chat: when they said so.
  const mute = useRef(new Map<string, number>());

  const saw = useCallback((id: string, questions: Question[], at: number) => setReads((prev) => {
    const items = latest.current.askers.find((x) => x.id === id)?.items ?? [];
    if (questions.length === 0 && items.length === 0) return prev;
    return { ...prev, [id]: readAsksOf(prev[id], questions, items, at) };
  }), []);
  const sawAsks = useCallback((key: string, session: string, questions: Question[], at: number) => saw(`${key} ${session}`, questions, at), [saw]);

  const readAsks = useCallback(() => {
    for (const a of latest.current.askers) {
      // One begun before the unlock does not stand in the way of one with it.
      const mine = `${a.id} ${a.token ?? ''}`;
      if (Date.now() - (mute.current.get(a.id) ?? -Infinity) < MUTE_MS || reading.current.has(mine)) continue;
      const { token } = a;
      const chat = isChatId(a.session);
      // A chat's questions are shown to an unlock only.
      if (chat && token === undefined) continue;
      reading.current.add(mine);
      const at = Date.now();
      if (chat) {
        openQuestions(a.conn, a.session, token).then((open) => {
          const of = Object.fromEntries(open.flatMap((q) => (q.item === null ? [] : [[q.item, q.question]])));
          setChatReads((prev) => ({ ...prev, [a.id]: { of, at, token: token! } }));
        }, (e) => {
          if (isApiError(e, 'locked') && e.lockReason === 'locked') latest.current.lock.forget(a.conn, token);
          if (!isApiError(e, 'gone')) return;
          mute.current.set(a.id, Date.now());
          setChatReads(({ [a.id]: _, ...rest }) => rest);
        }).finally(() => reading.current.delete(mine));
        continue;
      }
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

  // Only what was read under the unlock that still holds.
  const held = askers.filter((a) => chatReads[a.id] && chatReads[a.id].token === a.token).map((a) => a.id).join('\n');
  const lines = useMemo(() => {
    const shown = Object.fromEntries(held.split('\n').flatMap((id) => (chatReads[id] ? [[id, chatReads[id]]] : [])));
    return forYou(statuses, reads, shown);
  }, [statuses, reads, chatReads, held]);
  const value = useMemo(() => ({ statuses, lines, watch, readAsks, sawAsks }), [statuses, lines, watch, readAsks, sawAsks]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useRepoStatus(): RepoStatusState {
  const state = useContext(Context);
  if (!state) throw new Error('useRepoStatus must be used inside RepoStatusProvider');
  return state;
}
