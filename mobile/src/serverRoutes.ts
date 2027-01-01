import { isChatId } from './agentChats';
import type { ServerStatus } from './serverStatus';
import type { Role } from './types';

/** The pages of a repo, as the folders under app/repo/[key] name them. */
export type RepoPage = 'claude' | 'chat' | 'checks' | 'check' | 'room' | 'terminal' | 'files' | 'file' | 'services' | 'device';

const OWNER_PAGES: RepoPage[] = ['claude', 'chat', 'checks', 'check', 'room', 'terminal', 'files', 'file', 'services', 'device'];
const RESTRICTED_PAGES: RepoPage[] = ['checks', 'check', 'room'];

/** The one rule for who sees what: the owner every page; a tester, a probe, or a role not read yet the checks and the room. */
export function pagesFor(role: Role | undefined): RepoPage[] {
  return role === 'owner' ? OWNER_PAGES : RESTRICTED_PAGES;
}

export function mayOpen(role: Role | undefined, page: RepoPage): boolean {
  return pagesFor(role).includes(page);
}

/** What an address in a repo shows. `gone`: the phone no longer has the repo. `off`: it is not to be contacted now.
 * `refused`: the page is not for this role. */
export type Gate = 'show' | 'connecting' | 'off' | 'gone' | 'refused';

/** Only a role that is known is refused: until then the page waits, or a tapped buzz would be lost on a cold start.
 * `noRole`: its config was read and names none, so it stays with what a tester sees. `page` null is the page of the
 * repo itself, which waits only where a role is sure to come: it has the way to remove the repo. */
export function gate(page: RepoPage | null, at: {
  known: boolean; off: boolean; role: Role | undefined; noRole: boolean; ofComputer: boolean; status: ServerStatus | undefined;
}): Gate {
  if (!at.known) return 'gone';
  if (at.off) return 'off';
  const waits = at.role === undefined && !at.noRole;
  if (page === null) return waits && at.ofComputer && (at.status === undefined || at.status === 'ok') ? 'connecting' : 'show';
  if (mayOpen(at.role, page)) return 'show';
  return waits ? 'connecting' : 'refused';
}

/** The page of a repo (`key` is its `serverKey`), or one of the pages below it. */
export function repoHref(key: string, page?: RepoPage, query: Record<string, string | null | undefined> = {}): string {
  const base = `/repo/${encodeURIComponent(key)}${page ? `/${page}` : ''}`;
  const pairs = Object.entries(query).flatMap(([k, v]) => (v ? [`${k}=${encodeURIComponent(v)}`] : []));
  return pairs.length > 0 ? `${base}?${pairs.join('&')}` : base;
}

export function checkHref(key: string, id: number): string {
  return `${repoHref(key, 'check')}/${id}`;
}

/** The page of a chat, or the chat with Claude in one terminal, at one of its replies if `item` names it. */
export function chatHref(key: string, session: string, item?: string): string {
  return `${repoHref(key, isChatId(session) ? 'chat' : 'claude')}/${encodeURIComponent(session)}${item ? `?item=${encodeURIComponent(item)}` : ''}`;
}

export function computerHref(id: string): string {
  return `/computer/${encodeURIComponent(id)}`;
}

/** A key or id from its param in an address; an array takes its first, nothing is null. */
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

const RENAMED: Record<string, RepoPage> = {
  queue: 'checks', shells: 'terminal', devices: 'device', room: 'room', files: 'files', services: 'services',
};

/** Where an address that is no page leads: those of app 1.0.0 to what took their place, any other to For you. */
export function movedTo(address: string): string {
  const [path, search = ''] = address.split(/\?(.*)/s);
  const [, top, key, tab] = path.split('/');
  const pairs = search.split('&').filter(Boolean);
  const named = pairs.find((p) => p.startsWith('server='));
  const rest = pairs.filter((p) => p !== named).join('&');
  const at = (raw: string | undefined, page?: RepoPage) => {
    const k = keyFromParam(raw);
    return k === null ? '/' : repoHref(k, page) + (page && rest ? `?${rest}` : '');
  };
  if (top === 'server') return at(key, RENAMED[tab]);
  if (top === 'inbox') return at(named?.slice('server='.length), 'claude');
  if (top === 'file') return at(named?.slice('server='.length), 'file');
  return '/';
}
