import { rotateToken, type Device, type TokenKind } from './api';
import type { Connection } from './types';

/** The devices the owner has yet to answer. */
export function waitingCount(devices: Device[]): number {
  return devices.filter((d) => d.state === 'pending').length;
}

export function waitingLine(n: number): string {
  return `${n} ${n === 1 ? 'device' : 'devices'} waiting`;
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

/** The dashboard's confirm copy. */
export function rotateConfirm(kind: TokenKind): string {
  return `Rotate the ${kind} token? Everyone using it is signed out and its devices are forgotten.`
    + (kind === 'owner' ? ' This phone stays signed in.' : '');
}

/** Rotates `kind`. The server forgets every device of that kind except this phone's, so rotating the owner token
 * only needs the new token saved; the device secret stays as it is. Other kinds change nothing locally. */
export async function rotate(
  conn: Connection,
  kind: TokenKind,
  saveToken: (token: string) => void | Promise<void>,
  unlock?: string,
): Promise<void> {
  const rotated = await rotateToken(conn, kind, unlock);
  if (kind === 'owner') await saveToken(rotated.token);
}
