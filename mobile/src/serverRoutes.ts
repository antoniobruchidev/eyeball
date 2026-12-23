import type { ServerStatus } from './serverStatus';
import type { Role } from './types';

/** The pages of a repo, as the folders under app/repo/[key] name them. */
export type RepoPage = 'claude' | 'checks' | 'check' | 'room' | 'terminal' | 'files' | 'file' | 'services' | 'device';

const OWNER_PAGES: RepoPage[] = ['claude', 'checks', 'check', 'room', 'terminal', 'files', 'file', 'services', 'device'];
const RESTRICTED_PAGES: RepoPage[] = ['checks', 'check', 'room'];

/** The one rule for who sees what: the owner every page; a tester, a probe, or a role not read yet the checks and the room. */
export function pagesFor(role: Role | undefined): RepoPage[] {
  return role === 'owner' ? OWNER_PAGES : RESTRICTED_PAGES;
}

export function mayOpen(role: Role | undefined, page: RepoPage): boolean {
  return pagesFor(role).includes(page);
}

/** Whether the role in a repo is still on its way, so that a page it may not have yet should wait. Not for a single
 * repo, which may be too old to ever say, nor for one that does not answer. */
export function unreadYet(role: Role | undefined, ofComputer: boolean, status: ServerStatus | undefined): boolean {
  return role === undefined && ofComputer && (status === undefined || status === 'ok');
}

/** What an address in a repo shows. `gone`: the phone no longer has the repo. `off`: it is not to be contacted now.
 * `refused`: the page is not for this role. */
export type Gate = 'show' | 'connecting' | 'off' | 'gone' | 'refused';

/** `page` null is the page of the repo itself, which waits too: a moment later it would show other rows. */
export function gate(page: RepoPage | null, at: {
  known: boolean; off: boolean; role: Role | undefined; ofComputer: boolean; status: ServerStatus | undefined;
}): Gate {
  if (!at.known) return 'gone';
  if (at.off) return 'off';
  const may = page !== null && mayOpen(at.role, page);
  if (!may && unreadYet(at.role, at.ofComputer, at.status)) return 'connecting';
  return may || page === null ? 'show' : 'refused';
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
