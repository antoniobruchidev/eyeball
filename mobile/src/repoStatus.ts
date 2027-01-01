import type { ChatRow } from './agentChatApi';
import { agentOf, runningChats } from './agentChats';
import type { AgentSession, InboxItem } from './api';
import { computerLine, noAddress } from './computerText';
import type { ComputerView, RepoRow, RepoState } from './computers';
import { relativeTime } from './devices';
import { serverKey, type Server } from './servers';
import type { ServerStatus, ServerSummary } from './serverStatus';
import { claudeRunning } from './terminalSessions';
import type { Role } from './types';

/** Everything the lists say about one repo that has an address. */
export interface RepoStatus {
  key: string;
  /** With its computer, where another repo has the same name. */
  name: string;
  /** The name of its computer; null for a single repo. */
  computer: string | null;
  computerId: string | null;
  role: Role | undefined;
  /** Not contacted now, so nothing is known of it. */
  off: boolean;
  status: ServerStatus | undefined;
  /** When it last answered; 0 for never. */
  seenAt: number;
  pending: number;
  first: string | null;
  items: InboxItem[];
  room: number;
  /** Null where they were never read. */
  sessions: AgentSession[] | null;
  /** The chats of its dashboard; null where they were never read. */
  chats: ChatRow[] | null;
  /** The lists, of 'chats' and 'terminals', that could not be read several times in a row. */
  failing?: string[];
}

export const nameOf = (s: Server): string => s.project ?? s.conn.host;

/** The repos in the order of the Repos page. */
export function repoStatuses({ servers, computers, summaries, roles, sessions, chats, failing = {} }: {
  servers: Server[];
  computers: ComputerView[];
  summaries: Record<string, ServerSummary>;
  roles: Record<string, Role>;
  sessions: Record<string, AgentSession[]>;
  chats: Record<string, ChatRow[]>;
  failing?: Record<string, string[]>;
}): RepoStatus[] {
  const ordered = [
    ...computers.flatMap((c) => c.repos.flatMap((r) => servers.find((s) => s.computer === c.id && s.slug === r.slug) ?? [])),
    ...servers.filter((s) => !s.computer),
  ];
  const names = ordered.map(nameOf);
  return ordered.map((s): RepoStatus => {
    const key = serverKey(s);
    const name = nameOf(s);
    const computer = computers.find((c) => c.id === s.computer)?.name ?? null;
    const known = summaries[key];
    return {
      key,
      name: names.filter((n) => n === name).length > 1 ? `${name} on ${computer ?? s.conn.host}` : name,
      computer,
      computerId: s.computer ?? null,
      role: roles[key],
      off: s.off === true,
      status: known?.status,
      seenAt: known?.seenAt ?? 0,
      pending: known?.pending ?? 0,
      first: known?.first ?? null,
      items: known?.items ?? [],
      room: known?.room ?? 0,
      sessions: sessions[key] ?? null,
      chats: chats[key] ?? null,
      failing: failing[key],
    };
  });
}

/** A line of the Repos page. Without a key there is no page to open: `reason` says why. */
export interface ListedRepo { id: string; name: string; key: string | null; reason: string | null }

/** `instead`: what stands in place of the repos. */
export interface ComputerGroup { computer: ComputerView; rows: ListedRepo[]; instead: string | null }

/** The Repos page: every repo of every computer, then the keys of the single ones. */
export function repoList(servers: Server[], computers: ComputerView[]): { groups: ComputerGroup[]; singles: string[] } {
  const listed = (c: ComputerView, r: RepoRow): ListedRepo => {
    const server = servers.find((s) => s.computer === c.id && s.slug === r.slug);
    return { id: r.slug, name: r.name, key: server ? serverKey(server) : null, reason: server ? null : noAddress(r) };
  };
  return {
    groups: computers.map((computer) => {
      const shut = computer.status === 'rejected' || computer.status === 'waiting' || computer.status === 'denied';
      const instead = shut || (computer.status === 'ok' && computer.repos.length === 0) ? computerLine(computer) : null;
      return { computer, rows: shut ? [] : computer.repos.map((r) => listed(computer, r)), instead };
    }),
    singles: servers.filter((s) => !s.computer).map(serverKey),
  };
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
export const messages = (n: number) => plural(n, 'new message', 'new messages');

export function lastSeen(at: number, now: number = Date.now()): string {
  return `last seen ${relativeTime(new Date(at).toISOString(), now)}`;
}

/** What the agents do in a repo, the most urgent first and each agent once; null when none is there. */
export function agentLine(r: RepoStatus): string | null {
  const said = new Map<string, { rank: number; words: string }>();
  const say = (who: string | null, rank: number, words: string) => {
    const name = who ?? 'A chat';
    if (rank < (said.get(name)?.rank ?? Infinity)) said.set(name, { rank, words });
  };
  const chats = runningChats(r.chats ?? []);
  for (const i of r.items) {
    if (i.kind === 'permission') say(agentOf(r.chats, i), 0, 'asks you something');
    if (i.kind === 'reply') say(agentOf(r.chats, i), 1, 'has replied');
  }
  for (const c of chats) {
    if (c.status === 'asking') say(c.agent_name, 0, 'asks you something');
    else if (c.status === 'working') say(c.agent_name, 2, 'is working');
    else if (c.status === 'starting') say(c.agent_name, 2, 'is starting');
    // Resting, or a status that is not known here.
    else say(c.agent_name, 4, 'chat open');
  }
  if (claudeRunning(r.sessions ?? [])) say('Claude', 3, 'is running');
  const parts = [...said].sort(([, a], [, b]) => a.rank - b.rank).map(([who, { words }]) => `${who} ${words}`);
  return parts.join(', ') || null;
}

/** A repo that is contacted, in words. */
export function stateLine(r: RepoStatus, now: number = Date.now()): string {
  switch (r.status) {
    case undefined: return 'Connecting…';
    case 'offline': return r.seenAt === 0 ? 'Does not answer' : `Does not answer, ${lastSeen(r.seenAt, now)}`;
    case 'rejected': return 'Its token has changed: connect it again';
    case 'waiting': return 'Waiting for approval';
    case 'denied': return 'This phone is not allowed';
  }
  const parts = [agentLine(r), r.pending > 0 ? `${r.pending} to check` : null, r.room > 0 ? messages(r.room) : null];
  return parts.filter(Boolean).join(', ') || 'Running';
}

/** The number beside a repo: all that waits there. */
export function waits(r: RepoStatus): number {
  return r.off ? 0 : r.pending + r.items.length + r.room;
}

export type Dot = 'on' | 'starting' | 'failed' | 'away' | 'off';

/** Which mark goes with a repo's state line. */
export function dotOf(r: RepoStatus, state: RepoState | undefined): Dot {
  if (r.off) return state === 'failed' ? 'failed' : state === 'starting' ? 'starting' : state === 'running' ? 'away' : 'off';
  return r.status === undefined ? 'starting' : r.status === 'ok' ? 'on' : r.status === 'offline' ? 'away' : 'failed';
}
