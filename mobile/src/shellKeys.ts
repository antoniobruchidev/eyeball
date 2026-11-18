// Key helpers for the terminal. Pure: no React Native imports.
import type { KeyName } from './shellBridge';

const ARROWS: Record<'up' | 'down' | 'right' | 'left', string> = {
  up: 'A',
  down: 'B',
  right: 'C',
  left: 'D',
};

/** Bytes a toolbar key sends; arrows use SS3 when the app asked for application cursor keys. */
export function keySequence(name: KeyName, appCursor: boolean): string {
  if (name === 'esc') return '\x1b';
  if (name === 'tab') return '\t';
  return (appCursor ? '\x1bO' : '\x1b[') + ARROWS[name];
}

/** Control-modified form of a single ASCII character; anything else is returned unchanged. */
export function ctrlOf(data: string): string {
  // Non-ASCII is left alone: 'ß'.toUpperCase() is 'SS', which would read as Ctrl-S.
  if (data.length !== 1 || data.charCodeAt(0) > 0x7f) return data;
  const code = data.toUpperCase().charCodeAt(0);
  if (code === 0x3f) return '\x7f';
  if (code === 0x20) return '\x00';
  if (code >= 0x40 && code <= 0x5f) return String.fromCharCode(code - 0x40);
  return data;
}

/** True when a back press follows an Escape closely enough to be the same gesture. */
export function swallowBack(lastEscAt: number | null, now: number): boolean {
  return lastEscAt !== null && now - lastEscAt < 400;
}
