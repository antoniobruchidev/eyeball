import type { ChatRow } from './agentChatApi';
import { isApiError, type InboxItem } from './api';
import type { ChatRead } from './forYou';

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
  // A newer server may name a status that is not known here.
  return LINES[row.status] ?? 'Running';
}

export function runningChats(rows: ChatRow[]): ChatRow[] {
  return rows.filter((r) => r.status !== 'ended');
}

/** What is said where a message did not go, or may not have. */
export function notSent(e: unknown): string {
  if (isApiError(e, 'unreachable')) return 'It is not known whether your message arrived. Look at the chat before you send it again.';
  return `Not sent: ${isApiError(e) ? e.message : 'something went wrong.'}`;
}

/** Whose notice it is. A chat may have left the list and kept its notice: then only the words of a question say it,
 * and of a reply it is not known (null). */
export function agentOf(rows: ChatRow[] | null, item: InboxItem): string | null {
  if (!isChatId(item.session_id)) return 'Claude';
  return rows?.find((r) => r.id === item.session_id)?.agent_name
    // These words are those of the server's `agentchat/notices.py`: change the two together.
    ?? /^(.+?) (?:asks you something|has a plan for you|wants to use )/.exec(item.message ?? '')?.[1]
    ?? null;
}

/** A repo's chats as they were listed, and under which unlock. */
export interface RowsRead { rows: ChatRow[]; token: string | undefined }

/** The questions of one chat as they were read: in which repo, and under which unlock. */
export type QuestionsRead = ChatRead & { key: string; token: string };

/** The lists without what was read under an unlock that is gone or replaced. The same object where nothing goes. */
export function forgetRows(all: Record<string, RowsRead>, tokenOf: (key: string) => string | undefined): Record<string, RowsRead> {
  const old = Object.entries(all).filter(([key, read]) => read.token !== undefined && tokenOf(key) !== read.token);
  if (old.length === 0) return all;
  const bare = (r: ChatRow): ChatRow => ({ ...r, title: null, reason: null, models: [], background: [], handoffs: [] });
  return { ...all, ...Object.fromEntries(old.map(([key, read]) => [key, { rows: read.rows.map(bare), token: undefined }])) };
}

/** The questions that may stay: those read under the unlock that holds, whose notice is still there. The same object
 * where nothing goes. */
export function forgetQuestions(all: Record<string, QuestionsRead>, tokenOf: (key: string) => string | undefined,
  noticed: (key: string, item: string) => boolean): Record<string, QuestionsRead> {
  const kept: Record<string, QuestionsRead> = {};
  let gone = false;
  for (const [id, read] of Object.entries(all)) {
    const of = tokenOf(read.key) === read.token ? Object.entries(read.of).filter(([item]) => noticed(read.key, item)) : [];
    const whole = of.length > 0 && of.length === Object.keys(read.of).length;
    if (!whole) gone = true;
    if (of.length > 0) kept[id] = whole ? read : { ...read, of: Object.fromEntries(of) };
  }
  return gone ? kept : all;
}
