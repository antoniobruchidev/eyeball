import { isApiError } from './api';
import { serverKey, type Server } from './servers';

/** `waiting`: the owner has not yet approved this phone; `denied`: the owner refused it. */
export type ServerStatus = 'ok' | 'offline' | 'rejected' | 'waiting' | 'denied';

/** What a tab shows: `pending` is the checks awaiting review; `inbox` the undismissed replies and prompts (owner servers only). */
export interface ServerSummary { status: ServerStatus; pending: number; inbox: number; room: number }

export type PollFailure = { ok: false; kind: 'unauthorized' | 'unreachable' | 'pending' | 'denied' | 'other' };
export type PollResult = { ok: true; pending: number } | PollFailure;

export function pollFailure(e: unknown): PollFailure {
  if (isApiError(e, 'unauthorized')) return { ok: false, kind: 'unauthorized' };
  if (isApiError(e, 'pending')) return { ok: false, kind: 'pending' };
  if (isApiError(e, 'denied')) return { ok: false, kind: 'denied' };
  if (isApiError(e, 'unreachable')) return { ok: false, kind: 'unreachable' };
  return { ok: false, kind: 'other' };
}

/** Offline, rejected, waiting and denied tabs carry no badge; a server error says nothing new, so what was known stays. */
export function summarize(prev: ServerSummary | undefined, result: PollResult): ServerSummary {
  const inbox = prev?.inbox ?? 0;
  const room = prev?.room ?? 0;
  if (result.ok) return { status: 'ok', pending: result.pending, inbox, room };
  if (result.kind === 'pending') return { status: 'waiting', pending: 0, inbox, room };
  if (result.kind === 'denied') return { status: 'denied', pending: 0, inbox, room };
  if (result.kind === 'unauthorized') return { status: 'rejected', pending: 0, inbox, room };
  if (result.kind === 'other' && prev) return prev;
  return { status: 'offline', pending: 0, inbox, room };
}

/** A fresh inbox count. The inbox never decides a tab's status: a refused
 * or failed inbox read just leaves the last count. */
export function withInbox(prev: ServerSummary | undefined, inbox: number): ServerSummary {
  return { ...(prev ?? { status: 'ok', pending: 0, room: 0 }), inbox };
}

/** A fresh unread-room count; like the inbox, it never decides a tab's status. */
export function withRoom(prev: ServerSummary | undefined, room: number): ServerSummary {
  return { ...(prev ?? { status: 'ok', pending: 0, inbox: 0 }), room };
}

/** Unread room messages across the tabs that are up. */
export function roomTotal(summaries: Record<string, ServerSummary>): number {
  return Object.values(summaries).reduce((n, s) => n + (s.status === 'ok' ? s.room : 0), 0);
}

/** What the catch-up icon shows: everything waiting on the tabs that are up. */
export function inboxTotal(summaries: Record<string, ServerSummary>): number {
  return Object.values(summaries).reduce((n, s) => n + (s.status === 'ok' ? s.inbox : 0), 0);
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
