import { isChatId } from './agentChats';
import type { InboxItem } from './api';
import { filesRoute } from './files';
import { chatHref, repoHref } from './serverRoutes';

const time = (i: InboxItem): number => Date.parse(i.created_at) || 0;

/** A repo's items as its Claude page lists them: questions (Claude is stuck) before the rest, newest first within each. */
export function sortInbox(items: InboxItem[]): InboxItem[] {
  const rank = (i: InboxItem) => (i.kind === 'permission' ? 0 : 1);
  return [...items].sort((a, b) => rank(a) - rank(b) || time(b) - time(a));
}

/** "5m", "3h", "2d": how long an item has been waiting. */
export function ageOf(createdAt: string, now: number): string {
  const s = Math.max(0, Math.floor((now - (Date.parse(createdAt) || now)) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

/** What a row is called. */
export function kindLabel(item: InboxItem): string {
  return item.kind === 'permission' ? 'needs permission' : item.kind === 'file' ? 'file' : 'reply';
}

/** Where tapping a row goes: a file, the tree under a folder, or the terminal or chat where an agent asks. Replies play, so they have no route. */
export function itemRoute(key: string, item: InboxItem): string | null {
  switch (item.kind) {
    case 'reply': return null;
    case 'permission': return isChatId(item.session_id) ? chatHref(key, item.session_id!) : repoHref(key, 'terminal', { session: item.session_id });
    case 'file': return item.is_dir && item.path
      ? filesRoute(key, { prefix: item.path, checkout: item.checkout })
      : repoHref(key, 'file', { item: item.id });
  }
}
