import { getInboxItem, listInbox } from './api';
import type { Connection } from './types';

/** What the file screen opens: a file from the inbox (by item, or the newest one Claude sent) or a path in the repo. */
export interface Target {
  path: string;
  checkout: string | null;
  reason: string | null;
  sentAt: string | null;
  /** Claude sent a directory: the tree shows it, not the file viewer. */
  isDir: boolean;
}

export async function resolveTarget(
  conn: Connection,
  p: { item?: string; latest?: string; path?: string; checkout?: string },
): Promise<Target> {
  if (p.item) {
    const it = await getInboxItem(conn, p.item);
    if (it.kind !== 'file' || !it.path) throw new Error('that item is not a file');
    return { path: it.path, checkout: it.checkout, reason: it.reason, sentAt: it.created_at, isDir: it.is_dir };
  }
  if (p.latest) {
    // Newest first, so the first file is the latest one.
    const it = (await listInbox(conn)).find((i) => i.kind === 'file' && i.path);
    if (!it) throw new Error('Claude has not sent a file');
    return { path: it.path!, checkout: it.checkout, reason: it.reason, sentAt: it.created_at, isDir: it.is_dir };
  }
  if (!p.path) throw new Error('no file given');
  return { path: p.path, checkout: p.checkout || null, reason: null, sentAt: null, isDir: false };
}
