import type { ChatQuestion } from './agentChatApi';
import { agentOf, isChatId, runningChats } from './agentChats';
import type { Device, InboxItem, Question } from './api';
import type { AskRead } from './ask';
import type { ComputerView } from './computers';
import { askText, relativeTime } from './devices';
import { itemRoute } from './inbox';
import { agentLine, lastSeen, messages, nameOf, type RepoStatus } from './repoStatus';
import { chatHref, computerHref, repoHref } from './serverRoutes';
import { serverKey, type Server } from './servers';
import { claudeRunning } from './terminalSessions';

export interface Line {
  /** Stays the same while what the line says changes. */
  id: string;
  /** The repo's. */
  key: string;
  title: string;
  detail: string;
  route: string;
  count?: number;
  /** When its repo last answered, if it does not now. */
  lastSeen: number | null;
}

/** `question`: what the card of a terminal asks, `chat`: that of a chat; both null where only the notice of it is known,
 * which is the inbox's `item`. */
export interface AskLine extends Line {
  who: string; session: string | null; item: string | null; question: Question | null; chat: ChatQuestion | null; readAt: number;
}

/** The open questions of a chat, each by its notice, and when they were read. */
export interface ChatRead { of: Record<string, ChatQuestion>; at: number }

/** The lines of For you, by part. */
export interface ForYou { asks: AskLine[]; checks: Line[]; fresh: Line[]; working: Line[] }

const time = (i: InboxItem) => Date.parse(i.created_at) || 0;

/** What waits for the person, from what is known of each repo. `repos` come in the order of the Repos page, and the
 * lines of a part keep it, so that they do not change places; only the questions go by age. `reads`: the questions of
 * the terminals that have a notice, by repo and session; `chats`: those of the chats, likewise. */
export function forYou(repos: RepoStatus[], reads: Record<string, AskRead> = {}, chats: Record<string, ChatRead> = {}): ForYou {
  const out: ForYou = { asks: [], checks: [], fresh: [], working: [] };
  const asked: { at: number; line: AskLine }[] = [];
  for (const r of repos) {
    // One that was stopped waits for nothing, and one that turned this phone away has nothing to show it.
    if (r.off || (r.status !== undefined && r.status !== 'ok' && r.status !== 'offline')) continue;
    const { key, name } = r;
    const line = (what: string, title: string, detail: string, route: string, count?: number): Line => ({
      id: `${what} ${key}`, key, title, detail, route, lastSeen: r.status === 'offline' ? r.seenAt : null, ...(count === undefined ? {} : { count }),
    });
    const of = (kind: InboxItem['kind']) => (r.role === 'owner' ? r.items.filter((i) => i.kind === kind).sort((a, b) => time(b) - time(a)) : []);
    const [questions, replies, files] = [of('permission'), of('reply'), of('file')];
    const ask = (id: string, at: number, what: string, agent: string | null, session: string | null, item: string | null, card: Partial<AskLine>) => {
      const who = `${agent ?? 'A chat'} in ${name}`;
      const route = session !== null && isChatId(session) ? chatHref(key, session) : repoHref(key, 'terminal', { session });
      const l = line('ask', `${who} asks`, what, route);
      asked.push({ at, line: { ...l, id: `${l.id} ${id}`, who, session, item, question: null, chat: null, readAt: 0, ...card } });
    };
    const noticed = (i: InboxItem, card: Partial<AskLine> = {}) =>
      ask(i.id, time(i), i.message || i.first_line || 'It needs your permission', agentOf(r.chats, i), i.session_id, i.id, card);
    for (const session of new Set(questions.map((i) => i.session_id))) {
      const notices = questions.filter((i) => i.session_id === session);
      if (isChatId(session)) {
        const read = chats[`${key} ${session}`];
        for (const i of notices) noticed(i, read?.of[i.id] ? { chat: read.of[i.id], readAt: read.at } : {});
        continue;
      }
      const read = reads[`${key} ${session}`];
      for (const q of read?.questions ?? []) if (!q.hidden) ask(q.id, Date.parse(q.at) || 0, '', 'Claude', session, null, { question: q, readAt: read.at });
      // One whose question is known stands there as the question, or is over.
      for (const i of notices) if (!read?.of[i.id]) noticed(i);
    }
    if (r.pending > 0) {
      const first = r.first ?? '';
      out.checks.push(line('checks', name, r.pending === 1 ? first : `${r.pending} checks, first: ${first}`, repoHref(key, 'checks'), r.pending));
    }
    if (replies.length > 0) {
      const names = [...new Set(replies.map((i) => agentOf(r.chats, i)))];
      const from = names.includes(null) ? '' : ` from ${names.join(' and ')}`;
      const title = replies.length === 1 ? `${names[0] ?? 'A chat'} has replied` : `${replies.length} replies${from}`;
      out.fresh.push(line('reply', `${name}: ${title}`, replies[0].first_line,
        replies[0].session_id ? chatHref(key, replies[0].session_id, replies[0].id) : repoHref(key, 'claude', { all: '1' })));
    }
    if (files.length > 0) {
      const [f] = files;
      const title = files.length > 1 ? `Claude sent ${files.length} files` : `Claude sent a ${f.is_dir ? 'folder' : 'file'}`;
      out.fresh.push(line('file', `${name}: ${title}`, f.path ?? f.first_line, (files.length === 1 && itemRoute(key, f)) || repoHref(key, 'claude', { all: '1' })));
    }
    if (r.room > 0) out.fresh.push(line('room', `${name}: ${messages(r.room)}`, 'In the room', repoHref(key, 'room')));
    const runs = claudeRunning(r.sessions ?? []) || runningChats(r.chats ?? []).length > 0;
    if (r.role === 'owner' && questions.length === 0 && replies.length === 0 && runs) {
      out.working.push(line('claude', `${name}: ${agentLine(r)}`, '', repoHref(key, 'claude')));
    }
  }
  out.asks = asked.sort((a, b) => a.at - b.at).map((a) => a.line);
  return out;
}

/** What really needs the person: the lines of the first two parts. */
export function badge(f: ForYou): number {
  return f.asks.length + f.checks.length;
}

/** A line as a screen reader says it. */
export function lineLabel(l: Line, now: number = Date.now()): string {
  return [l.title, l.detail, l.lastSeen ? lastSeen(l.lastSeen, now) : ''].filter(Boolean).join(', ');
}

export interface Trouble { id: string; text: string; route: string }

/** Why something may be missing above: a computer or repo that does not answer, or needs the person first. */
export function troubles(computers: Pick<ComputerView, 'id' | 'name' | 'status' | 'seenAt'>[], repos: RepoStatus[], now: number = Date.now()): Trouble[] {
  const silent = (at: number) => `does not answer${at > 0 ? `, last seen ${relativeTime(new Date(at).toISOString(), now)}` : ''}`;
  const say = { rejected: 'needs its code scanned again', waiting: 'has not let this phone in yet', denied: 'does not allow this phone' };
  const shut = new Set(computers.filter((c) => c.status !== 'ok').map((c) => c.id));
  return [
    ...computers.flatMap((c): Trouble[] => (c.status === undefined || c.status === 'ok' ? [] : [{
      id: c.id, text: `${c.name} ${c.status === 'offline' ? silent(c.seenAt) : say[c.status]}`, route: computerHref(c.id),
    }])),
    // Its computer says it for all of its repos.
    ...repos.filter((r) => !r.off && r.status !== undefined && r.status !== 'ok' && !(r.computerId !== null && shut.has(r.computerId)))
      .map((r): Trouble => ({
        id: r.key,
        text: `${r.name} ${r.status === 'offline' ? silent(r.seenAt) : r.status === 'rejected' ? 'no longer takes this phone’s token' : say[r.status as 'waiting' | 'denied']}`,
        route: repoHref(r.key),
      })),
  ];
}

/** What an empty For you says. With nobody to answer, `troubles` below it say who is missing. */
export function quiet(repos: RepoStatus[], computers: Pick<ComputerView, 'status'>[]): string {
  const known = [...repos.filter((r) => !r.off).map((r) => r.status), ...computers.map((c) => c.status)];
  if (known.includes('ok')) return 'Nothing waits for you.';
  return known.includes(undefined) ? 'Connecting…' : 'Nothing else waits for you.';
}

/** The devices that need the owner. Every repo of a computer lists the same devices of the owner, who are told once. */
export function deviceNotices(servers: Server[], devices: Record<string, Device[]>): Trouble[] {
  const out = new Map<string, Trouble>();
  for (const s of servers) {
    const key = serverKey(s);
    for (const d of s.off ? [] : devices[key] ?? []) {
      const { title } = askText(d);
      const [id, text, route] = s.computer && d.kind === 'owner'
        ? [`${s.computer} ${d.id}`, title, computerHref(s.computer)]
        : [`${key} ${d.id}`, `${nameOf(s)}: ${title}`, repoHref(key, 'device')];
      out.set(id, { id, text, route });
    }
  }
  return [...out.values()];
}
