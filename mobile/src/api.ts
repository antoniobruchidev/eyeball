import type { Connection, Counts, Role, Task, Verdict } from './types';

export const TIMEOUT_MS = 5000;

export interface TaskList {
  tasks: Task[];
  counts: Counts;
}

export type ApiErrorKind = 'unreachable' | 'unauthorized' | 'server';

export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  constructor(kind: ApiErrorKind, message: string) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
  }
}

export function isApiError(e: unknown, kind?: ApiErrorKind): e is ApiError {
  if (typeof e !== 'object' || e === null) return false;
  const err = e as { name?: unknown; kind?: unknown };
  return err.name === 'ApiError' && (kind === undefined || err.kind === kind);
}

export function describeError(e: unknown): string {
  return isApiError(e) ? e.message : 'Something went wrong';
}

export function baseUrl(conn: Connection): string {
  const host = conn.host.includes(':') ? `[${conn.host}]` : conn.host;
  return `${conn.secure ? 'https' : 'http'}://${host}:${conn.port}`;
}

function apiHeaders(conn: Connection, json: boolean): Record<string, string> {
  const headers: Record<string, string> = {
    cookie: `eyeball_remote=${conn.token}`,
    'x-eyeball-dashboard': '1',
  };
  if (json) headers['content-type'] = 'application/json';
  return headers;
}

async function send(conn: Connection, path: string, init: RequestInit, timeoutMs: number = TIMEOUT_MS): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    // 'omit' keeps the platform cookie jars out of it: the hand-set Cookie
    // header is then the only one sent, on iOS and Android alike.
    return await fetch(`${baseUrl(conn)}${path}`, {
      ...init,
      credentials: 'omit',
      signal: controller.signal,
    });
  } catch {
    throw new ApiError('unreachable', `Can't reach ${conn.host}:${conn.port}`);
  } finally {
    clearTimeout(timer);
  }
}

// RN's URL polyfill doesn't implement `pathname`, so match the string.
function landedOnLogin(url: string | undefined): boolean {
  return !!url && /^[a-z]+:\/\/[^/]+\/login(?:[?#]|$)/i.test(url);
}

async function parse<T>(res: Response): Promise<T> {
  if (res.status === 401 || landedOnLogin(res.url)) {
    throw new ApiError('unauthorized', 'Token rejected');
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json())?.detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError('server', typeof detail === 'string' ? detail : `Server error (HTTP ${res.status})`);
  }
  try {
    return (await res.json()) as T;
  } catch {
    // A 2xx that isn't JSON is the login page served after a redirect.
    throw new ApiError('unauthorized', 'Token rejected');
  }
}

export async function listTasks(conn: Connection): Promise<TaskList> {
  const res = await send(conn, '/api/tasks?status=pending,screened', {
    headers: apiHeaders(conn, false),
  });
  return parse<TaskList>(res);
}

export async function setVerdict(
  conn: Connection,
  id: number,
  verdict: Verdict,
  note: string | null,
): Promise<Task> {
  const res = await send(conn, `/api/tasks/${id}/verdict`, {
    method: 'POST',
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ verdict, note, preview_version: null }),
  });
  return parse<Task>(res);
}

export async function getConfig(conn: Connection): Promise<unknown> {
  const res = await send(conn, '/api/config', { headers: apiHeaders(conn, false) });
  return parse<unknown>(res);
}

/** A 2xx with no body expected; the same refusals as `parse`. */
async function expectOk(res: Response): Promise<void> {
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  if (!res.ok) await parse<unknown>(res);
}

function pushTokens(conn: Connection, method: 'POST' | 'DELETE', token: string): Promise<Response> {
  return send(conn, '/api/push/tokens', {
    method,
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ token }),
  });
}

/** Ask this (owner) server to buzz this device. Idempotent. */
export async function registerPush(conn: Connection, token: string): Promise<void> {
  await expectOk(await pushTokens(conn, 'POST', token));
}

/** Stop this server buzzing this device. */
export async function unregisterPush(conn: Connection, token: string): Promise<void> {
  await expectOk(await pushTokens(conn, 'DELETE', token));
}

/** Which repo a server serves; null from a server too old to say. */
export function identityOf(config: unknown): { id: string; project: string } | null {
  const c = config as { server_id?: unknown; project?: unknown } | null;
  return typeof c?.server_id === 'string' && typeof c?.project === 'string'
    ? { id: c.server_id, project: c.project }
    : null;
}

/** The restricted roles are the tester and the probe; an older server sends no role, and that was always the owner's token. */
export function roleOf(config: unknown): Role {
  const role = (config as { role?: unknown } | null)?.role;
  return role === 'tester' || role === 'probe' ? role : 'owner';
}

/** The project's app URL (base_url), which task routes are joined to. */
export function appUrlOf(config: unknown): string {
  const url = (config as { base_url?: unknown } | null)?.base_url;
  return typeof url === 'string' ? url : '';
}

/** The project's declared app roles; an older server sends none. */
export function rolesOf(config: unknown): string[] {
  const roles = (config as { roles?: unknown } | null)?.roles;
  return Array.isArray(roles) ? roles.filter((r): r is string => typeof r === 'string') : [];
}

async function login(conn: Connection): Promise<TaskList> {
  const res = await send(conn, '/login', {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: `token=${encodeURIComponent(conn.token)}`,
  });
  if (res.status === 403) throw new ApiError('unauthorized', 'Token rejected');
  return listTasks(conn);
}

/** Log in and prove it with the queue. With no scheme known yet, https is
 * tried first (a dashboard in TLS mode serves nothing else off-machine), and
 * http only when https was unreachable — never after a refusal, so a wrong
 * token is reported as one. Returns the connection that worked, so the
 * caller saves the scheme and later requests skip the probe. */
export async function connect(conn: Connection): Promise<{ conn: Connection; list: TaskList }> {
  if (conn.secure !== undefined) return { conn, list: await login(conn) };
  const secure = { ...conn, secure: true };
  try {
    return { conn: secure, list: await login(secure) };
  } catch (e) {
    if (!isApiError(e, 'unreachable')) throw e;
  }
  const plain = { ...conn, secure: false };
  return { conn: plain, list: await login(plain) };
}

export interface AgentSession {
  id: string;
  agent: string | null;
  exited: boolean;
}

export async function listTerminalSessions(conn: Connection): Promise<AgentSession[]> {
  const res = await send(conn, '/api/terminal/sessions', { headers: apiHeaders(conn, false) });
  return (await parse<{ sessions: AgentSession[] }>(res)).sessions;
}

/** Single-use and short-lived: fetch one right before opening each socket. */
export async function terminalTicket(conn: Connection, id: string): Promise<string> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/ticket`, {
    method: 'POST',
    headers: apiHeaders(conn, false),
  });
  return (await parse<{ ticket: string }>(res)).ticket;
}

/** Always passive: the app watches, it never types or resizes. */
export function terminalSocketUrl(conn: Connection, ticket: string): string {
  return `${baseUrl(conn).replace(/^http/, 'ws')}/api/terminal/ws?ticket=${encodeURIComponent(ticket)}&passive=1`;
}

export function terminalFlagsOf(config: unknown): { terminal: boolean; voice: boolean } {
  const c = config as { terminal?: unknown; voice?: unknown } | null;
  return { terminal: c?.terminal === true, voice: c?.voice === true };
}

/** A first clip waits for the server to load Whisper (up to 120 s) and
 * transcribe (up to 60 s). */
export const VOICE_TIMEOUT_MS = 200_000;

export class VoiceUploadError extends Error {
  readonly transcript: string | null;
  constructor(message: string, transcript: string | null) {
    super(message);
    this.name = 'VoiceUploadError';
    this.transcript = transcript;
  }
}

export async function sendVoiceClip(
  conn: Connection,
  sessionId: string,
  clip: Blob,
): Promise<{ text: string; injected: boolean }> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(sessionId)}/voice`, {
    method: 'POST',
    headers: { ...apiHeaders(conn, false), 'content-type': 'application/octet-stream' },
    body: clip,
  }, VOICE_TIMEOUT_MS);
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  let body: { detail?: unknown; text?: unknown; injected?: unknown } = {};
  try {
    body = await res.json();
  } catch {
    // Fall through to the generic message below.
  }
  if (!res.ok) {
    throw new VoiceUploadError(
      typeof body.detail === 'string' ? body.detail : `Server error (HTTP ${res.status})`,
      typeof body.text === 'string' ? body.text : null,
    );
  }
  return { text: typeof body.text === 'string' ? body.text : '', injected: body.injected === true };
}

export type ReplySegment =
  | { kind: 'speak'; text: string }
  | { kind: 'code'; n: number; lang: string; text: string }
  | { kind: 'table'; n: number; text: string };

export interface Reply {
  id: string;
  created_at: string;
  segments: ReplySegment[];
  markdown: string;
}

export async function fetchReply(conn: Connection, sessionId: string, replyId: string): Promise<Reply> {
  const res = await send(
    conn,
    `/api/terminal/sessions/${encodeURIComponent(sessionId)}/replies/${encodeURIComponent(replyId)}`,
    { headers: apiHeaders(conn, false) },
  );
  return parse<Reply>(res);
}

/** Something Claude left for the owner: a finished reply, or a permission prompt waiting in a session. */
export interface InboxItem {
  id: string;
  kind: 'reply' | 'permission';
  session_id: string;
  created_at: string;
  first_line: string;
  message: string | null;
}

export interface InboxItemDetail extends InboxItem {
  markdown: string | null;
  segments: ReplySegment[] | null;
}

/** What is still undismissed on this (owner) server, newest first. */
export async function listInbox(conn: Connection): Promise<InboxItem[]> {
  const res = await send(conn, '/api/inbox', { headers: apiHeaders(conn, false) });
  return (await parse<{ items: InboxItem[] }>(res)).items;
}

export async function getInboxItem(conn: Connection, id: string): Promise<InboxItemDetail> {
  const res = await send(conn, `/api/inbox/${encodeURIComponent(id)}`, { headers: apiHeaders(conn, false) });
  return parse<InboxItemDetail>(res);
}

/** Idempotent: an item already dismissed stays dismissed. */
export async function dismissInboxItem(conn: Connection, id: string): Promise<void> {
  const res = await send(conn, `/api/inbox/${encodeURIComponent(id)}/dismiss`, {
    method: 'POST',
    headers: apiHeaders(conn, false),
  });
  await expectOk(res);
}
