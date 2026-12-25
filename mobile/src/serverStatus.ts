import { isApiError, type InboxItem, type TaskList } from './api';
import { serverKey, type Server } from './servers';

/** `waiting`: the owner has not yet approved this phone; `denied`: the owner refused it. */
export type ServerStatus = 'ok' | 'offline' | 'rejected' | 'waiting' | 'denied';

/** What the last answers of a repo said. `pending` is the checks awaiting review and `first` the title of the first;
 * `items` the undismissed replies, files and questions (owner only); `seenAt` when it last answered, 0 for never. */
export interface ServerSummary { status: ServerStatus; pending: number; first: string | null; items: InboxItem[]; room: number; seenAt: number;
  /** The last question went unanswered. One such answer is often only a slow network, so it is the second that counts. */
  missed?: true }

export type PollFailure = { ok: false; kind: 'unauthorized' | 'unreachable' | 'pending' | 'denied' | 'other' };
export type PollResult = { ok: true; pending: number; first: string | null } | PollFailure;

const NOTHING: ServerSummary = { status: 'ok', pending: 0, first: null, items: [], room: 0, seenAt: 0 };

export const pollSuccess = ({ tasks }: TaskList): PollResult => ({ ok: true, pending: tasks.length, first: tasks[0]?.title ?? null });

export function pollFailure(e: unknown): PollFailure {
  if (isApiError(e, 'unauthorized')) return { ok: false, kind: 'unauthorized' };
  if (isApiError(e, 'pending')) return { ok: false, kind: 'pending' };
  if (isApiError(e, 'denied')) return { ok: false, kind: 'denied' };
  if (isApiError(e, 'unreachable')) return { ok: false, kind: 'unreachable' };
  return { ok: false, kind: 'other' };
}

/** One that does not answer keeps what was known; a phone turned away is shown no checks. An error on the computer
 * says nothing new, so it changes nothing. */
export function summarize(prev: ServerSummary = NOTHING, result: PollResult, now: number): ServerSummary {
  if (result.ok) return { ...prev, status: 'ok', pending: result.pending, first: result.first, seenAt: now, missed: undefined };
  switch (result.kind) {
    case 'other': return prev === NOTHING ? { ...prev, status: 'offline' } : prev;
    case 'unreachable': return prev.status === 'ok' && prev.seenAt > 0 && !prev.missed ? { ...prev, missed: true } : { ...prev, status: 'offline' };
    case 'pending': return { ...prev, status: 'waiting', pending: 0, first: null };
    case 'denied': return { ...prev, status: 'denied', pending: 0, first: null };
    case 'unauthorized': return { ...prev, status: 'rejected', pending: 0, first: null };
  }
}

/** A fresh inbox. It never decides the status: a refused or failed read just leaves the last one. */
export function withInbox(prev: ServerSummary = NOTHING, items: InboxItem[]): ServerSummary {
  return { ...prev, items };
}

/** A fresh unread-room count; like the inbox, it never decides the status. */
export function withRoom(prev: ServerSummary = NOTHING, room: number): ServerSummary {
  return { ...prev, room };
}

/** A poll's answer counts only while its server (`id` is its `serverKey`) is
 * still listed and the list has not been removed from or added to since the
 * poll started (`started` vs `now`): otherwise a removed tab, or an old
 * token's 401, would come back. */
export function isCurrent(started: number, servers: Server[], id: string, now: number): boolean {
  return started === now && servers.some((s) => serverKey(s) === id);
}

/** Whether a tab's /api/config is still to be read this launch. Read once,
 * keyed by `serverKey`: a server too old to send its id never gains one, so
 * the id cannot be what decides. A failed read waits for the server to
 * answer a task poll again. */
export function needsConfig(key: string, read: Set<string>, failed: Set<string>): boolean {
  return !read.has(key) && !failed.has(key);
}
