import { isApiError, VoiceUploadError, type AgentSession, type ChatMessage, type ChatPage, type InboxItem, type Question } from './api';

/** One reading of the chat: the how manieth, when it began, and what it asked for. */
export interface Read { n: number; at: number; after: number }

/** What the phone has of the chat with Claude in one terminal. */
export interface Chat {
  /** The computer's name for this conversation. */
  id: string;
  /** In their order. */
  messages: ChatMessage[];
  /** The next reading asks for what changed since. */
  after: number;
  working: boolean;
  complete: boolean;
  questions: Question[];
  read: Read;
}

const time = (at: string) => Date.parse(at) || 0;
const top = (messages: ChatMessage[]) => messages.reduce((n, m) => Math.max(n, m.seq), 0);

/** Adds a page to what is known. Pages may arrive in any order: of each message the latest state counts, and for the
 * rest the latest reading. */
export function mergeChat(prev: Chat | null, page: ChatPage, read: Read): Chat {
  const late = prev !== null && read.n < prev.read.n;
  const same = prev?.id === page.chat;
  if (late && !same) return prev;
  const known = new Map((same ? prev.messages : []).map((m) => [m.id, m]));
  for (const m of page.messages) if (!(known.get(m.id)?.seq! > m.seq)) known.set(m.id, m);
  const messages = [...known.values()].sort((a, b) => time(a.at) - time(b.at) || a.seq - b.seq);
  // A conversation taken up again keeps messages that `after` has passed: it is read once more from the beginning.
  const after = !same && read.after > 0 ? 0 : Math.max(same ? prev.after : 0, top(messages));
  if (late) return { ...prev, messages, after };
  return { id: page.chat, messages, after, working: page.state === 'working', complete: page.complete, questions: page.questions, read };
}

/** A typed message on its way. `sent`: Claude has it, but its hook has not reported it yet. `unknown`: no answer came,
 * and the text is back in the field. `shown`: the chat has it as a message already, while its answer is still to come. */
export interface Mine { id: number; text: string; state: 'sending' | 'sent' | 'unknown'; after: number; chat: string; shown?: boolean }

/** Its lines as the computer types them (`voice.clean_transcript`): without control characters. Blank space is not compared. */
const lines = (text: string) => text.replace(/\x1b\[201~/g, '').replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, '')
  .split('\n').map((l) => l.replace(/\s+/g, ' ').trim()).filter(Boolean);

/** The typed messages that a message is made of, line for line: one, or several that waited and that Claude took as one. */
function madeOf(message: string[], waiting: { id: number; lines: string[] }[]): number[] {
  for (let first = 0; first < waiting.length; first += 1) {
    const ids: number[] = [];
    let at = 0;
    for (const one of waiting.slice(first)) {
      if (at === message.length) break;
      if (one.lines.length > 0 && one.lines.every((l, i) => l === message[at + i])) { ids.push(one.id); at += one.lines.length; }
    }
    if (ids.length > 0 && at === message.length) return ids;
  }
  return [];
}

/** Those that the chat shows as messages by now, the oldest first, or never will because the conversation is another.
 * `spent`: the messages that stand for one already, so that of two alike the second waits for its own. */
export function landed(mine: Mine[], chat: Chat, spent: string[] = []): { ids: number[]; spent: string[] } {
  const ids = mine.filter((one) => one.chat !== chat.id && one.state === 'sent').map((one) => one.id);
  const used = [...spent];
  for (const m of chat.messages) {
    if (m.who !== 'owner' || used.includes(m.id)) continue;
    const waiting = mine.filter((one) => !one.shown && !ids.includes(one.id) && m.seq > one.after);
    const found = waiting.length === 0 ? [] : madeOf(lines(m.markdown), waiting.map((one) => ({ id: one.id, lines: lines(one.text) })));
    if (found.length > 0) { ids.push(...found); used.push(m.id); }
  }
  // One that Claude took together with other words never finds its message: it goes when that has its reply.
  const others = chat.messages.filter((m) => m.who === 'owner' && !used.includes(m.id));
  for (const one of mine) {
    if (one.state !== 'sent' || ids.includes(one.id)) continue;
    if (others.some((o) => o.seq > one.after && chat.messages.some((m) => m.who === 'claude' && m.final && m.seq > o.seq))) ids.push(one.id);
  }
  return { ids, spent: used };
}

/** The first line as the computer cuts it for the inbox. */
export function firstLine(markdown: string): string {
  const line = markdown.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/).find((l) => l.trim() !== '') ?? '';
  return Array.from(line.trim().replace(/^[#\-*> ]+/, '').trim()).slice(0, 120).join('');
}

/** A reply comes when Claude has finished a message, whose time is that of its beginning. */
const WRITES_WITHIN_MS = 180_000;

/** Which message each reply of the inbox is (item to message). The two do not name each other, so it goes by the
 * first line, and by what was there shortly before the reply came. */
export function matchReplies(messages: ChatMessage[], items: InboxItem[]): Map<string, string> {
  const out = new Map<string, string>();
  const taken = new Set<string>();
  const said = messages.filter((m) => m.who === 'claude').reverse();
  const replies = items.filter((i) => i.kind === 'reply').sort((a, b) => time(b.created_at) - time(a.created_at));
  for (const i of replies) {
    const before = (x: ChatMessage) => time(i.created_at) - time(x.at);
    const m = said.find((x) => !taken.has(x.id) && before(x) >= -2000 && before(x) <= WRITES_WITHIN_MS && firstLine(x.markdown) === i.first_line);
    if (m) { taken.add(m.id); out.set(i.id, m.id); }
  }
  return out;
}

export type Entry =
  /** `item`: its reply in the inbox, not yet read. */
  | { kind: 'message'; id: string; message: ChatMessage; item: string | null }
  | { kind: 'reply' | 'file'; id: string; item: InboxItem }
  | { kind: 'mine'; id: string; mine: Mine };

/** Everything the chat shows, oldest first. */
export function timeline(messages: ChatMessage[], items: InboxItem[], mine: Mine[]): Entry[] {
  const of = matchReplies(messages, items);
  const itemOf = new Map([...of].map(([item, message]) => [message, item]));
  const all: { at: number; entry: Entry }[] = messages.map((m) => ({ at: time(m.at), entry: { kind: 'message', id: m.id, message: m, item: itemOf.get(m.id) ?? null } }));
  for (const i of items) {
    if (i.kind === 'file' || (i.kind === 'reply' && !of.has(i.id))) all.push({ at: time(i.created_at), entry: { kind: i.kind, id: i.id, item: i } });
  }
  return [
    ...all.sort((a, b) => a.at - b.at).map((x) => x.entry),
    ...mine.filter((m) => m.state !== 'unknown' && !m.shown).map((m): Entry => ({ kind: 'mine', id: `mine ${m.id}`, mine: m })),
  ];
}

/** What stands at the field after a message did not go. `to`: where the person can do something about it. */
export interface Note { text: string; to: 'terminal' | null; reason: string | null }

/** Why a typed or spoken message did not go; `known` false when it may have. `how`: what makes the repo ready for the chat. */
export function refusalOf(e: unknown, how: string): { known: boolean; note: Note } {
  if (!isApiError(e)) return { known: true, note: { text: 'Not sent: something went wrong.', to: null, reason: null } };
  if (e.kind === 'unreachable') {
    return { known: false, note: { text: 'It is not known whether your message arrived. Look in the terminal before you send it again.', to: 'terminal', reason: null } };
  }
  const reason = e.reason ?? null;
  return { known: true, note: { text: `Not sent: ${reasonText(reason, how) ?? (e.lockReason === 'locked' ? 'the terminal was locked again. Unlock it, then tap Send.' : e.message)}`,
    to: reason === 'question_open' || reason === 'not_foreground' ? 'terminal' : null, reason } };
}

/** The computer's refusals in the words of the app; null for one it does not know. */
export function reasonText(reason: string | null, how: string): string | null {
  switch (reason) {
    // It may also be that Claude is still taking an answer.
    case 'question_open': return 'Claude’s question comes first. If you see none here, wait a moment or look in the terminal.';
    case 'not_foreground': return 'Claude is not in front in its terminal.';
    case 'hooks_old': return `this Claude was started before the repo was made ready for the phone chat. Your voice still works. ${how}`;
    default: return null;
  }
}

/** The same for a spoken message, whose take stays to be sent again. */
export function voiceRefusal(e: unknown): { message: string; transcript: string | null } {
  if (isApiError(e, 'unreachable')) return { message: 'It is not known whether your message arrived. Look in the terminal before you send it again.', transcript: null };
  if (!(e instanceof VoiceUploadError)) return { message: e instanceof Error ? e.message : 'could not send the voice message', transcript: null };
  const why = e.reason === 'hooks_old' ? null : reasonText(e.reason, '');
  return { message: why ? `Not sent: ${why}` : e.message, transcript: e.transcript };
}

/** Text ends with Enter, which would answer an open question with yes, so while one is open nothing can be written. A
 * mere notice of one holds nothing back here: it may be over, and the computer refuses the text if it is not. */
export function blockOf(questions: Question[]): { text: string; terminal: boolean } | null {
  if (questions.length === 0) return null;
  const terminal = !questions.some((q) => !q.hidden && q.answerable);
  return { text: `Answer Claude’s question first. It ${terminal ? 'waits in the terminal' : 'is just above'}.`, terminal };
}

/** Why the chat is not all of the conversation, in one line. `old`: the computer says that the repo lacks the hooks for
 * the chat. `replies`: how many replies came that are not in it, which shows the same. */
export function gapText({ complete, messages, old, replies }: { complete: boolean; messages: number; old: boolean; replies: number }, how: string): string | null {
  if (complete) return null;
  return messages === 0 && (old || replies > 0) ? `Only finished replies show here. ${how}` : 'Earlier messages are in the terminal.';
}

/** What gets a repo ready for the chat. `computer`: the name of its computer, if that has the manager's page. */
export function readyText(computer: string | null): string {
  return `${computer ? `On the repo manager’s page of ${computer} press Update for the phone chat` : 'On the computer, run eyeball init in this repo'}, then start Claude again.`;
}

export type Place = { kind: 'loading' | 'none' | 'list' } | { kind: 'chat'; session: string };

/** What the Claude page of a repo shows: its one chat at once, or the list. `opened`: the one it has shown so far. */
export function chatPlace(live: string[] | null, opened: string | null, all: boolean): Place {
  if (!all && opened !== null) return { kind: 'chat', session: opened };
  if (live === null) return { kind: 'loading' };
  if (live.length === 0) return { kind: 'none' };
  return !all && live.length === 1 ? { kind: 'chat', session: live[0] } : { kind: 'list' };
}

/** Whether Claude is in a terminal: one that the list does not have yet may just have been opened. */
export function claudeIn(sessions: AgentSession[] | null, id: string): 'here' | 'left' | 'ended' {
  const s = sessions?.find((x) => x.id === id);
  if (!s) return 'here';
  return s.exited ? 'ended' : s.agent === 'claude' ? 'here' : 'left';
}

/** Whether the reader is at the end, where the list follows what is new. */
export function atEnd({ offset, view, content }: { offset: number; view: number; content: number }): boolean {
  return offset + view >= content - 40;
}
