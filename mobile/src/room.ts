import type { RoomMessage, RoomPage, Role } from './types';

/** The server's limits, which the composer and the recorder stop at. */
export const MAX_CHARS = 4000;
export const COUNTER_FROM = 3500;
export const MAX_NOTE_MS = 120_000;

/** Fold `incoming` into the cache: by id, ascending, and without anything the
 * owner has cleared. Ids are never reused, so "id <= cleared_through" is
 * exactly "was in the room when it was cleared". */
export function merge(prev: RoomMessage[], incoming: RoomMessage[], clearedThrough = 0): RoomMessage[] {
  const byId = new Map<number, RoomMessage>();
  for (const m of prev) byId.set(m.id, m);
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].filter((m) => m.id > clearedThrough).sort((a, b) => a.id - b.id);
}

/** Refetch the newest page (which also carries deletions in it), then page
 * forward from the cache if a burst of messages left a gap before it. */
export async function syncRoom(
  prev: RoomMessage[],
  fetchPage: (after: number) => Promise<RoomPage>,
): Promise<RoomMessage[]> {
  const first = await fetchPage(0);
  let cleared = first.cleared_through;
  let out = merge(prev, first.messages, cleared);
  const lastCached = prev.length ? prev[prev.length - 1].id : 0;
  const oldestNew = first.messages.length ? first.messages[0].id : Infinity;
  if (lastCached > 0 && oldestNew > lastCached + 1) {
    let after = lastCached;
    for (;;) {
      const next = await fetchPage(after);
      cleared = Math.max(cleared, next.cleared_through);
      out = merge(out, next.messages, cleared);
      if (next.messages.length < 200) break;
      after = next.messages[next.messages.length - 1].id;
    }
  }
  return out;
}

/** How the room renders for one server. The role comes from that server's own
 * config read (ServersContext's `roles`), never from QueueContext, whose role
 * is the selected server's and reads 'owner' before its config has loaded.
 * Unknown is not the owner: owner controls appear only once the server said so.
 * The server still decides every action; this only hides buttons. */
export function roomView(roles: Record<string, Role>, serverId: string | null): { owner: boolean; role: Role } {
  const known = serverId !== null ? roles[serverId] : undefined;
  return { owner: known === 'owner', role: known ?? 'tester' };
}

/** Everyone may delete their own; only the owner may delete another's. The server decides; this only hides the button. */
export function canDelete(m: RoomMessage, role: Role): boolean {
  return m.mine || role === 'owner';
}

/** "You" for your own, "Owner" for the owner as a restricted role sees them. */
export function senderLabel(m: RoomMessage, role: Role): string {
  if (m.mine) return 'You';
  if (role !== 'owner' && m.sender.kind === 'owner') return 'Owner';
  return m.sender.name;
}

export interface TextPart { text: string; href?: string }

/** Split text into plain runs and http(s) links. Anything else that looks
 * like a link (javascript:, data:) stays plain text. */
export function linkify(text: string): TextPart[] {
  const parts: TextPart[] = [];
  const re = /https?:\/\/[^\s<>]+/g;
  let last = 0;
  for (const match of text.matchAll(re)) {
    const start = match.index;
    // Sentence punctuation after a link is not part of it.
    const url = match[0].replace(/[.,;:!?)\]}'"]+$/, '');
    let ok = false;
    try { ok = /^https?:\/\//i.test(url) && url.length > 8; } catch { /* plain text */ }
    if (!ok) continue;
    if (start > last) parts.push({ text: text.slice(last, start) });
    parts.push({ text: url, href: url });
    last = start + url.length;
  }
  if (last < text.length) parts.push({ text: text.slice(last) });
  return parts;
}

/** The measured length of a recording, as the server accepts it: whole milliseconds, 1 to the limit. */
export function clampDuration(ms: number): number {
  return Math.min(MAX_NOTE_MS, Math.max(1, Math.round(ms)));
}

/** m:ss */
export function formatElapsed(ms: number): string {
  const seconds = Math.floor(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
