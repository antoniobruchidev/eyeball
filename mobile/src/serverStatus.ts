import { isApiError } from './api';
import { serverKey, type Server } from './servers';

export type ServerStatus = 'ok' | 'offline' | 'rejected';

/** What a tab shows: `pending` is the checks awaiting review; `inbox` stays 0 until the inbox exists. */
export interface ServerSummary { status: ServerStatus; pending: number; inbox: number }

export type PollFailure = { ok: false; kind: 'unauthorized' | 'unreachable' | 'other' };
export type PollResult = { ok: true; pending: number } | PollFailure;

export function pollFailure(e: unknown): PollFailure {
  if (isApiError(e, 'unauthorized')) return { ok: false, kind: 'unauthorized' };
  if (isApiError(e, 'unreachable')) return { ok: false, kind: 'unreachable' };
  return { ok: false, kind: 'other' };
}

/** Offline and rejected tabs carry no badge; a server error says nothing new, so what was known stays. */
export function summarize(prev: ServerSummary | undefined, result: PollResult): ServerSummary {
  const inbox = prev?.inbox ?? 0;
  if (result.ok) return { status: 'ok', pending: result.pending, inbox };
  if (result.kind === 'unauthorized') return { status: 'rejected', pending: 0, inbox };
  if (result.kind === 'other' && prev) return prev;
  return { status: 'offline', pending: 0, inbox };
}

/** A poll's answer counts only while its server (`id` is its `serverKey`) is
 * still listed and the list has not been removed from or added to since the
 * poll started (`started` vs `now`): otherwise a removed tab, or an old
 * token's 401, would come back. */
export function isCurrent(started: number, servers: Server[], id: string, now: number): boolean {
  return started === now && servers.some((s) => serverKey(s) === id);
}
