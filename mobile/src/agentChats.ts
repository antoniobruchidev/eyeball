import type { ChatRow } from './agentChatApi';
import type { InboxItem } from './api';

/** A chat's id begins so; a terminal's never does. */
export function isChatId(id: string | null): boolean {
  return id?.startsWith('c_') === true;
}

/** Without the unlock it has no title. */
export function chatTitle(row: ChatRow): string {
  return row.title === null ? row.agent_name : row.title || 'New chat';
}

const LINES: Record<ChatRow['status'], string> = {
  asking: 'Asks you something', working: 'Working', starting: 'Starting', ended: 'Ended', idle: 'Waits for you',
};

export function chatLine(row: ChatRow): string {
  return LINES[row.status];
}

export function runningChats(rows: ChatRow[]): ChatRow[] {
  return rows.filter((r) => r.status !== 'ended');
}

/** Whose notice it is. A chat may have left the list and kept its notice: then only the words of a question say it,
 * and of a reply it is not known (null). */
export function agentOf(rows: ChatRow[] | null, item: InboxItem): string | null {
  if (!isChatId(item.session_id)) return 'Claude';
  return rows?.find((r) => r.id === item.session_id)?.agent_name
    ?? /^(.+?) (?:asks you something|has a plan for you|wants to use )/.exec(item.message ?? '')?.[1]
    ?? null;
}
