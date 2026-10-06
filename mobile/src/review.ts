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
