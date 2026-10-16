import type { InboxItem } from './api';
import type { Server } from './servers';

export interface InboxGroup { server: Server; items: InboxItem[] }

const time = (i: InboxItem): number => Date.parse(i.created_at) || 0;
const newestFirst = (a: InboxItem, b: InboxItem) => time(b) - time(a);

/** The catch-up screen's sections: one per repo with something waiting,
 * permission prompts (Claude is stuck) before replies, newest first within
 * each kind, and the repo with the most recent item on top. */
export function groupInbox(byServer: InboxGroup[]): InboxGroup[] {
  return byServer
    .filter((g) => g.items.length > 0)
    .map((g) => ({
      server: g.server,
      items: [
        ...g.items.filter((i) => i.kind === 'permission').sort(newestFirst),
        ...g.items.filter((i) => i.kind !== 'permission').sort(newestFirst),
      ],
    }))
    .sort((a, b) => Math.max(...b.items.map(time)) - Math.max(...a.items.map(time)));
}

/** "5m", "3h", "2d": how long an item has been waiting. */
export function ageOf(createdAt: string, now: number): string {
  const s = Math.max(0, Math.floor((now - (Date.parse(createdAt) || now)) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}
