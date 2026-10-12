import type { TaskList } from './api';
import type { Task } from './types';

export function headerLine(list: TaskList): string {
  const awaiting = `${list.tasks.length} awaiting review`;
  return list.counts.failed > 0 ? `${awaiting} · ${list.counts.failed} failed` : awaiting;
}

export function findTask(list: TaskList, id: number): Task | undefined {
  return list.tasks.find((t) => t.id === id);
}

/** Which verdict buttons are enabled. Mirrors the server: a fail needs a note. */
export function verdictButtons({ note, busy }: { note: string; busy: boolean }): {
  pass: boolean;
  fail: boolean;
} {
  if (busy) return { pass: false, fail: false };
  return { pass: true, fail: note.trim().length > 0 };
}

export function notePayload(note: string): string | null {
  const trimmed = note.trim();
  return trimmed ? trimmed : null;
}

/**
 * The task to show after `id` gets its verdict: the one after it, else the
 * one before, never `id` itself. Called with the list as it was when the
 * verdict was given, before the refresh drops `id` — so the answer does not
 * depend on how fast the server replies.
 */
export function nextAfter(tasks: Task[], id: number): number | null {
  const index = tasks.findIndex((t) => t.id === id);
  const rest = tasks.filter((t) => t.id !== id);
  if (rest.length === 0) return null;
  if (index === -1) return rest[0].id;
  return (rest[index] ?? rest[rest.length - 1]).id;
}
