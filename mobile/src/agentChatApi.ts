import { ApiError, apiHeaders, baseUrl, parse, send, TAP_TIMEOUT_MS, TIMEOUT_MS, VOICE_TIMEOUT_MS, withUnlock, type Reply } from './api';
import type { Connection } from './types';

/** The chats of the dashboard with an agent: what the server's `agentchat` sends, as in `web/src/lib/chatApi.ts`, and
 * one function for each route that the phone uses. */

export interface ChatAnswer {
  answer: 'allow' | 'always' | 'deny';
  reason: string | null;
  /** For a choice: the text of each question, and what was answered. */
  answers: Record<string, string> | null;
}

export interface ChatQuestion {
  id: string;
  kind: 'permission' | 'choice' | 'plan';
  tool: string;
  title: string;
  input: Record<string, unknown>;
  why: string | null;
  /** For a command that is known to run in another folder than the chat's. */
  folder?: string;
  always: { rules: string[]; saved: string } | null;
  /** For a plan: the mode that its approval sets. */
  mode_after: string | null;
  state: 'open' | 'answered' | 'gone';
  answer: ChatAnswer | null;
}

/** A file that was uploaded for a message. */
export interface SentFile { id: string; name: string; size: number }

export interface UserItem { id: string; t: 'user'; text: string; from: 'owner' | 'eyeball'; files?: { name: string }[] }
export interface ReplyItem {
  id: string;
  t: 'reply';
  text: string;
  done: boolean;
  /** The session's own file has it not, or at another place: what came before cannot be asked for by it. */
  unplaced?: boolean;
}
export interface ActionItem {
  id: string;
  t: 'action';
  tool: string;
  input: Record<string, unknown>;
  result: string | null;
  failed: boolean;
  /** It was not allowed, so it did not run. `failed` is true then too. */
  denied?: boolean;
  /** As a reply's. */
  unplaced?: boolean;
  done: boolean;
}
export interface QuestionItem { id: string; t: 'question'; question: ChatQuestion }
export interface NoteItem { id: string; t: 'note'; text: string; offer: 'sign_in' | 'resume' | 'terminal' | null }
export type ChatItem = UserItem | ReplyItem | ActionItem | QuestionItem | NoteItem;

export interface ChatState {
  id: string;
  agent: string;
  /** What the agent is called. */
  agent_name: string;
  session_id: string | null;
  /** Empty until the first message. */
  title: string;
  branch: string | null;
  status: 'starting' | 'idle' | 'working' | 'asking' | 'ended';
  mode: string | null;
  modes: { value: string; name: string; about: string | null }[];
  model: string | null;
  models: { value: string; name: string }[];
  commands: { name: string; description: string }[];
  /** Messages that wait to be sent. `held`: until the owner sends another. */
  queue: { id: string; text: string; held: boolean; files?: SentFile[] }[];
  background: { id: string; text: string }[];
  /** The commands the agent handed to the owner and does not know the end of. */
  handoffs: { id: string; text: string }[];
  /** Why it ended, if not on purpose. */
  reason: string | null;
}

/** A chat in the list. Without the unlock the title and the reason are null, and `models`, `background` and `handoffs`
 * empty. */
export type ChatRow = Omit<ChatState, 'queue' | 'commands' | 'title'> & { title: string | null };

export type ChatFrame =
  | { f: 'snapshot'; state: ChatState; items: ChatItem[]; earlier: boolean }
  | { f: 'state'; state: ChatState }
  | { f: 'item'; item: ChatItem }
  | { f: 'piece'; id: string; text: string };

export interface ChatPage { items: ChatItem[]; earlier: boolean }

const at = (id: string, rest = '') => `/api/chats/${encodeURIComponent(id)}${rest}`;

/** The server reads a session for up to 60 s (`agentchat/reading.py`). */
const SESSION_TIMEOUT_MS = 65_000;

const unknown = () => new ApiError('server', 'The computer sent an answer that the app does not know');

/** What is used as a list, or as a text, has to be one. */
function list<T>(value: T[] | undefined): T[] {
  if (!Array.isArray(value)) throw unknown();
  return value;
}

function text(value: string | undefined): string {
  if (typeof value !== 'string') throw unknown();
  return value;
}

/** As `parse`, but a 404 says that the chat, or what was asked for in it, is not there. */
async function answered<T>(res: Response): Promise<T> {
  if (res.status !== 404) return parse<T>(res);
  const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  throw new ApiError('gone', typeof body?.detail === 'string' ? body.detail : 'That is not there any more');
}

async function read<T>(conn: Connection, path: string, unlock?: string, timeoutMs: number = TIMEOUT_MS): Promise<T> {
  return answered<T>(await send(conn, path, { headers: withUnlock(apiHeaders(conn, false), unlock) }, timeoutMs));
}

/** What changes something is never sent twice, and is waited for longer. */
async function act<T>(conn: Connection, method: 'POST' | 'DELETE', path: string, unlock?: string, body?: object): Promise<T> {
  return answered<T>(await send(conn, path, {
    method,
    headers: withUnlock(apiHeaders(conn, body !== undefined), unlock),
    body: body && JSON.stringify(body),
  }, TAP_TIMEOUT_MS, true));
}

/** The chats of all agents; none on a server that has no chats. */
export async function listChats(conn: Connection, unlock?: string): Promise<ChatRow[]> {
  const res = await send(conn, '/api/chats', { headers: withUnlock(apiHeaders(conn, false), unlock) });
  if (res.status === 404) return [];
  return list((await parse<{ chats: ChatRow[] } | null>(res))?.chats);
}

/** For one socket, within seconds: fetch it right before opening that. */
export async function chatTicket(conn: Connection, id: string, unlock?: string): Promise<string> {
  const res = await send(conn, at(id, '/ticket'), { method: 'POST', headers: withUnlock(apiHeaders(conn, false), unlock) });
  const ticket = (await answered<{ ticket?: unknown }>(res)).ticket;
  if (typeof ticket !== 'string') throw new ApiError('server', 'The computer did not issue a chat ticket');
  return ticket;
}

/** Opened with the headers of `terminalSocketHeaders`. */
export function chatSocketUrl(conn: Connection, ticket: string): string {
  return `${baseUrl(conn).replace(/^http/, 'ws')}/api/chats/ws?ticket=${encodeURIComponent(ticket)}`;
}

/** The items before the reply or action `before`. */
export async function earlierItems(conn: Connection, id: string, before: string, unlock?: string): Promise<ChatPage> {
  const page = await read<ChatPage | null>(conn, at(id, `/earlier?before=${encodeURIComponent(before)}`), unlock, SESSION_TIMEOUT_MS);
  return { items: list(page?.items), earlier: page?.earlier === true };
}

/** Sends it, or lets it wait its turn. Its id. */
export async function sendMessage(conn: Connection, id: string, message: string, unlock?: string): Promise<string> {
  return text((await act<{ id: string } | null>(conn, 'POST', at(id, '/messages'), unlock, { text: message }))?.id);
}

/** The text of a message that was still waiting, and now is not. */
export async function takeBack(conn: Connection, id: string, message: string, unlock?: string): Promise<string> {
  return text((await act<{ text: string } | null>(conn, 'DELETE', at(id, `/messages/${encodeURIComponent(message)}`), unlock))?.text);
}

export async function stopChat(conn: Connection, id: string, unlock?: string): Promise<void> {
  await act(conn, 'POST', at(id, '/stop'), unlock);
}

export async function answerChat(conn: Connection, id: string, question: string, answer: ChatAnswer, unlock?: string): Promise<void> {
  await act(conn, 'POST', at(id, `/questions/${encodeURIComponent(question)}/answer`), unlock, answer);
}

/** The oldest first. `item`: its notice in the inbox. */
export async function openQuestions(conn: Connection, id: string, unlock?: string): Promise<{ question: ChatQuestion; item: string | null }[]> {
  return list((await read<{ questions: { question: ChatQuestion; item: string | null }[] } | null>(conn, at(id, '/questions'), unlock))?.questions);
}

/** A reply in spoken parts, for the player. One that the chat no longer lists is read out of its session. */
export async function spokenReply(conn: Connection, id: string, item: string, unlock?: string): Promise<Reply> {
  const reply = await read<Omit<Reply, 'created_at'> | null>(conn, at(id, `/replies/${encodeURIComponent(item)}/spoken`), unlock, SESSION_TIMEOUT_MS);
  return { id: item, markdown: text(reply?.markdown), segments: list(reply?.segments), created_at: new Date().toISOString() };
}

/** The words of a clip. Nothing is sent to the agent. */
export async function hearClip(conn: Connection, id: string, clip: Blob, unlock?: string): Promise<string> {
  const res = await send(conn, at(id, '/voice'), {
    method: 'POST',
    headers: withUnlock({ ...apiHeaders(conn, false), 'content-type': 'application/octet-stream' }, unlock),
    body: clip,
  }, VOICE_TIMEOUT_MS, true);
  return text((await answered<{ text: string } | null>(res))?.text);
}
