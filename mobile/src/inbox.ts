import type { InboxItem } from './api';
import { filesRoute } from './files';
import type { ServerSummary } from './serverStatus';
import { serverKey, type Server } from './servers';
import type { Role } from './types';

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

/** The servers the catch-up screen can't reach, or null while that is not
 * known (or something is up). The owner servers once any role is known;
 * every server before then, since a cold start with the laptop asleep never
 * learns a role. Unknown until each of them has a first poll result. */
export function unreachableNames(
  servers: Server[],
  roles: Record<string, Role>,
  summaries: Record<string, ServerSummary>,
): string[] | null {
  const owners = servers.filter((s) => s.id !== null && !s.off && roles[serverKey(s)] === 'owner');
  const anyRoleKnown = servers.some((s) => roles[serverKey(s)] !== undefined);
  const watched = anyRoleKnown ? owners : servers.filter((s) => !s.off);
  if (watched.length === 0) return null;
  const statuses = watched.map((s) => summaries[serverKey(s)]?.status);
  if (statuses.some((st) => st === undefined || st === 'ok')) return null;
  return watched.map((s) => s.project ?? s.conn.host);
}

/** What a catch-up row is called. */
export function kindLabel(item: InboxItem): string {
  return item.kind === 'permission' ? 'needs permission' : item.kind === 'file' ? 'file' : 'reply';
}

/** Where tapping a file row goes: the file, or the tree under a directory. Replies play and prompts do nothing, so they have no route. */
export function itemRoute(serverId: string, item: InboxItem): string | null {
  if (item.kind !== 'file') return null;
  const s = encodeURIComponent(serverId);
  return item.is_dir && item.path
    ? filesRoute(serverId, { prefix: item.path })
    : `/file?server=${s}&item=${encodeURIComponent(item.id)}`;
}
