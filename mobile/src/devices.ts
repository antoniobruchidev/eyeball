import { baseUrl, type Device, type TokenKind } from './api';
import type { Connection } from './types';

/** The devices that need the owner: to be let in, or locked out after wrong terminal passwords. */
export function asking(devices: Device[]): Device[] {
  return devices.filter((d) => d.state === 'pending' || d.locked_out === true);
}

/** Those a repo asks for. The owner's devices are the whole computer's, so a repo of a computer leaves them to it. */
export function ofRepo(devices: Device[], hasComputer: boolean): Device[] {
  return hasComputer ? devices.filter((d) => d.kind !== 'owner') : devices;
}

/** Those a computer asks for: every one of its repos lists the same. */
export function ofComputer(lists: Device[][]): Device[] {
  const seen = new Set<string>();
  return lists.flat().filter((d) => d.kind === 'owner' && !seen.has(d.id) && !!seen.add(d.id));
}

const AS: Record<TokenKind, string> = { owner: 'your own device', tester: 'a tester', probe: 'a probe' };

/** Who asks, as what, and since when. */
export function askText(d: Device, now: number = Date.now()): { title: string; detail: string } {
  if (d.state !== 'pending') {
    const as = AS[d.kind];
    return { title: `${d.name} is locked out of the terminal`, detail: `Too many wrong passwords. ${as[0].toUpperCase()}${as.slice(1)}` };
  }
  return { title: `${d.name} asks to be let in`, detail: `As ${AS[d.kind]}, ${relativeTime(d.created_at, now)}` };
}

/** Where a device of this kind is answered, in a browser: only the repo knows its testers and probes. The address
 * carries no token, which would stay in the browser's history. */
export function answerAt(kind: TokenKind, repo: Connection, manager: Connection | null): { url: string; where: string } {
  return kind === 'owner' && manager
    ? { url: `${baseUrl(manager)}/`, where: 'the repo manager' }
    : { url: `${baseUrl(repo)}/`, where: 'the repo’s dashboard' };
}

/** "5 minutes ago" for an ISO stamp, as the dashboard words it. */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const then = Date.parse(iso);
  if (!iso || Number.isNaN(then)) return 'never';
  const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} ago`;
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return plural(minutes, 'minute');
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return plural(hours, 'hour');
  return plural(Math.floor(hours / 24), 'day');
}
