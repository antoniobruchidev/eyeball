import type { ServerStatus } from './serverStatus';
import type { Role } from './types';

/** The tabs of one server's screen. */
export type TabName = 'queue' | 'room' | 'devices' | 'files' | 'services' | 'shells';

const OWNER_TABS: TabName[] = ['queue', 'room', 'devices', 'files', 'services', 'shells'];
const RESTRICTED_TABS: TabName[] = ['queue', 'room'];

/** The owner sees every tab; a tester, a probe, or a role not read yet sees the queue and the room only. */
export function tabsFor(role: Role | undefined): TabName[] {
  return role === 'owner' ? [...OWNER_TABS] : [...RESTRICTED_TABS];
}

/** Whether `role` may open the tab named `tab`; an unknown role counts as restricted and a name that is no tab is refused. */
export function allowedTab(role: Role | undefined, tab: string): boolean {
  return (tabsFor(role) as string[]).includes(tab);
}

/** Whether the role of a server is still on its way, so that a tab it may not have yet should wait. Not for a single
 * repo, which may be too old to ever say, nor for one that does not answer. */
export function unreadYet(role: Role | undefined, ofComputer: boolean, status: ServerStatus | undefined): boolean {
  return role === undefined && ofComputer && (status === undefined || status === 'ok');
}

/** One server's screen (`key` is its `serverKey`), opened on `tab` when given. */
export function serverHref(key: string, tab?: TabName): string {
  const base = `/server/${encodeURIComponent(key)}`;
  return tab ? `${base}/${tab}` : base;
}

/** The server key from the route's `[key]` param; an array takes its first, nothing is null. */
export function keyFromParam(p: string | string[] | undefined): string | null {
  const raw = Array.isArray(p) ? p[0] : p;
  if (!raw) return null;
  try {
    return decodeURIComponent(raw);
  } catch {
    // Already decoded and holding a stray '%'.
    return raw;
  }
}
