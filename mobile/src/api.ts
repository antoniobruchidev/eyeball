import Constants from 'expo-constants';
import { Platform } from 'react-native';
import type { Declaration } from './groups';
import type { Connection, Counts, FileContent, FileTree, Role, RoomPage, Task, TaskFiles, Verdict } from './types';

export const TIMEOUT_MS = 5000;

export interface TaskList {
  tasks: Task[];
  counts: Counts;
}

/** `pending` and `denied`: the server knows this phone but the owner has not (or will not) let it in. */
/** `locked`: a gated action was refused because the terminal is locked (unlock first); never a rejected token. */
/** `gone`: a chat, or what was asked for in it, is not there any more. */
export type ApiErrorKind = 'unreachable' | 'unauthorized' | 'server' | 'pending' | 'denied' | 'locked' | 'gone';

/** Why a `locked` error was raised: `locked` an unlock would help; `no_password` (no terminal password is set on the
 * computer) and `locked_out` (too many wrong passwords) an unlock cannot fix, so they are shown, not asked about. */
export type LockReason = 'locked' | 'no_password' | 'locked_out';

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  /** Set by `connect` on a pending refusal: the connection that reached the server, device included, so the caller can keep it. */
  conn?: Connection;
  /** Set on `unreachable` when there was no answer in time: the request may have been carried out all the same. */
  timedOut?: true;
  /** Set on `locked` errors raised from the server's lock refusals. */
  readonly lockReason?: LockReason;
  /** Set on `server`: which of its refusals it is, where it says. */
  reason?: string;

  constructor(kind: ApiErrorKind, message: string, lockReason?: LockReason) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    if (lockReason !== undefined) this.lockReason = lockReason;
  }
}

type DeviceListener = (conn: Connection, secret: string) => void;
let deviceListener: DeviceListener | null = null;

/** Where a freshly minted device secret goes (ServersContext saves it). Every response that carries one is reported,
 * the refusals included: the first request to a server is exactly the one that mints it. */
export function setDeviceListener(listener: DeviceListener | null): void {
  deviceListener = listener;
}

type SchemeListener = (conn: Connection) => void;
let schemeListener: SchemeListener | null = null;

/** Where an http server found answering over https is reported (ServersContext saves it as secure). */
export function setSchemeListener(listener: SchemeListener | null): void {
  schemeListener = listener;
}

/** The name the owner sees when approving this phone. Header values must be printable ASCII. */
export function deviceName(): string {
  const raw = Constants.deviceName ?? (Platform.OS === 'ios' ? 'iPhone' : 'Android phone');
  const clean = raw.replace(/[^\x20-\x7e]/g, '').trim().slice(0, 60);
  return clean || (Platform.OS === 'ios' ? 'iPhone' : 'Android phone');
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

function cookieFor(conn: Connection): string {
  return conn.device ? `eyeball_remote=${conn.token}; eyeball_device=${conn.device}` : `eyeball_remote=${conn.token}`;
}

// A server mints a device for every request that arrives without one, so
// requests sent in parallel before the first answer would each leave a pending
// row on the owner's dashboard. One mint per address is in flight at a time:
// the others wait for its secret and send with it. `lastMinted` covers a
// request built from a connection saved before the secret was (a stale list entry).
//
// A secret the server no longer honours is as good as none: after a Forget
// (or Deny then Forget) every request carrying it would mint a row and buzz
// the owner. So an address whose secret was just replaced, or refused with
// device_pending/denied, is `unsettled`: its requests go through the same
// gate one at a time until a response accepts the secret it was sent. A
// replaced secret is remembered in `staleSecrets` and swapped for the newest
// one on any request still built with it.
const mintGate = new Map<string, Promise<string | undefined>>();
const lastMinted = new Map<string, string>();
const unsettled = new Set<string>();
const staleSecrets = new Set<string>();

// A server saved as http and later restarted in TLS mode answers only https on
// the same port. An unreachable http address is retried over https, at most
// once a minute; once https answers, the address stays on https for this run
// and the listener saves it. Never the other way: falling back from https to
// http would let anyone who can block https read the token in the clear.
const UPGRADE_RETRY_MS = 60_000;
const upgradeTried = new Map<string, number>();
const upgraded = new Set<string>();
// A timeout says the host is down, not that it changed scheme: a TLS port
// refuses plain http at once. Only a refusal is worth an https retry.

/** Test hook: forget what was minted. */
export function resetDeviceGate(): void {
  mintGate.clear();
  lastMinted.clear();
  unsettled.clear();
  staleSecrets.clear();
  upgradeTried.clear();
  upgraded.clear();
}

/** `conn` as its requests go out by now, to be saved: with the scheme and the device secret found since it was made,
 * and without the one-time pairing code. An answer carries a new secret only once, so a second try at the same
 * address must not lose it. */
export function settledConnection(conn: Connection): Connection {
  const { pair: _pair, ...kept } = conn;
  if (kept.secure === false && upgraded.has(baseUrl(kept))) kept.secure = true;
  const key = baseUrl(kept);
  const known = lastMinted.get(key);
  return known && (!kept.device || staleSecrets.has(`${key} ${kept.device}`)) ? { ...kept, device: known } : kept;
}

async function isDeviceRefusal(res: Response): Promise<boolean> {
  if (res.status !== 403) return false;
  const detail = await detailOf(res);
  return detail === 'device_pending' || detail === 'device_denied';
}

export function apiHeaders(conn: Connection, json: boolean): Record<string, string> {
  const headers: Record<string, string> = {
    cookie: cookieFor(conn),
    'x-eyeball-dashboard': '1',
    'x-eyeball-device-name': deviceName(),
  };
  if (conn.pair) headers['x-eyeball-pair'] = conn.pair;
  if (json) headers['content-type'] = 'application/json';
  return headers;
}

/** `once`: what must not go out twice is never tried over https as well; the next reading finds that out. */
export async function send(conn: Connection, path: string, init: RequestInit, timeoutMs: number = TIMEOUT_MS, once = false): Promise<Response> {
  if (conn.secure !== false) return sendAs(conn, path, init, timeoutMs);
  const plain = baseUrl(conn);
  const secure = { ...conn, secure: true };
  if (upgraded.has(plain)) return sendAs(secure, path, init, timeoutMs);
  if (once) return sendAs(conn, path, init, timeoutMs);
  try {
    return await sendAs(conn, path, init, timeoutMs);
  } catch (e) {
    const last = upgradeTried.get(plain);
    if (!isApiError(e, 'unreachable') || e.timedOut || (last !== undefined && Date.now() - last < UPGRADE_RETRY_MS)) throw e;
    upgradeTried.set(plain, Date.now());
    let res: Response;
    try {
      res = await sendAs(secure, path, init, timeoutMs);
    } catch {
      throw e;
    }
    upgraded.add(plain);
    schemeListener?.(conn);
    return res;
  }
}

async function sendAs(conn: Connection, path: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  const key = baseUrl(conn);
  let held = conn;
  let settle: ((secret: string | undefined) => void) | null = null;
  for (;;) {
    const known = lastMinted.get(key);
    if (known && (!held.device || staleSecrets.has(`${key} ${held.device}`))) held = { ...held, device: known };
    if (held.device && !unsettled.has(key)) break;
    const inflight = mintGate.get(key);
    if (!inflight) {
      const gate = new Promise<string | undefined>((resolve) => { settle = resolve; });
      mintGate.set(key, gate);
      // Cleared as soon as it settles, so a failed mint lets the next call try.
      void gate.then(() => { if (mintGate.get(key) === gate) mintGate.delete(key); });
      break;
    }
    // Whatever it minted is picked up from `lastMinted` at the top.
    await inflight;
  }
  const sent = init.headers as Record<string, string> | undefined;
  const headers = sent && held !== conn && 'cookie' in sent ? { ...sent, cookie: cookieFor(held) } : sent;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let minted: string | undefined;
  try {
    // 'omit' keeps the platform cookie jars out of it: the hand-set Cookie
    // header is then the only one sent, on iOS and Android alike.
    const res = await fetch(`${baseUrl(conn)}${path}`, {
      ...init,
      headers,
      credentials: 'omit',
      signal: controller.signal,
    });
    minted = res.headers?.get('x-eyeball-device') ?? undefined;
    if (minted) lastMinted.set(key, minted);
    if (held.device) {
      if (minted && minted !== held.device) {
        staleSecrets.add(`${key} ${held.device}`);
        unsettled.add(key);
      } else if (await isDeviceRefusal(res)) {
        unsettled.add(key);
      } else {
        unsettled.delete(key);
      }
    }
    if (minted && minted !== held.device) deviceListener?.(conn, minted);
    return res;
  } catch {
    const err = new ApiError('unreachable', `Can't reach ${conn.host}:${conn.port}`);
    if (controller.signal.aborted) err.timedOut = true;
    throw err;
  } finally {
    clearTimeout(timer);
    (settle as ((s: string | undefined) => void) | null)?.(minted);
  }
}

// RN's URL polyfill doesn't implement `pathname`, so match the string.
export function landedOnLogin(url: string | undefined): boolean {
  return !!url && /^[a-z]+:\/\/[^/]+\/login(?:[?#]|$)/i.test(url);
}

async function bodyOf(res: Response): Promise<{ detail?: unknown; reason?: unknown } | null> {
  try {
    return await res.clone().json();
  } catch {
    return null;
  }
}

async function detailOf(res: Response): Promise<unknown> {
  return (await bodyOf(res))?.detail;
}

/** The device refusals, which are 403s with their own detail; anything else is not one. */
async function deviceRefusal(res: Response): Promise<ApiError | null> {
  if (res.status !== 403) return null;
  const detail = await detailOf(res);
  if (detail !== 'device_pending' && detail !== 'device_denied') return null;
  const err = new ApiError(
    detail === 'device_pending' ? 'pending' : 'denied',
    detail === 'device_pending' ? 'Waiting for approval' : 'This phone is not allowed',
  );
  return err;
}

const LOCKED_MESSAGE = 'The terminal is locked';
const NO_PASSWORD_MESSAGE = 'Set a terminal password on the computer first: eyeball terminal-password';
const LOCKED_OUT_MESSAGE = 'Too many wrong passwords: try again later';

/** The lock's refusals as `locked` errors: 403 locked, 403 no_password, 423 locked out. Null for anything else. */
async function lockRefusal(res: Response): Promise<ApiError | null> {
  if (res.status === 423) return new ApiError('locked', LOCKED_OUT_MESSAGE, 'locked_out');
  if (res.status !== 403) return null;
  let body: { locked?: unknown; no_password?: unknown } | null = null;
  try {
    body = await res.clone().json();
  } catch {
    return null;
  }
  if (body?.locked === true) return new ApiError('locked', LOCKED_MESSAGE, 'locked');
  if (body?.no_password === true) return new ApiError('locked', NO_PASSWORD_MESSAGE, 'no_password');
  return null;
}

/** The header a gated request carries once the terminal is unlocked. */
const UNLOCK_HEADER = 'x-eyeball-terminal-unlock';

export function withUnlock(headers: Record<string, string>, unlock?: string): Record<string, string> {
  return unlock ? { ...headers, [UNLOCK_HEADER]: unlock } : headers;
}

export async function parse<T>(res: Response): Promise<T> {
  if (res.status === 401 || landedOnLogin(res.url)) {
    throw new ApiError('unauthorized', 'Token rejected');
  }
  if (!res.ok) {
    const locked = await lockRefusal(res);
    if (locked) throw locked;
    const refusal = await deviceRefusal(res);
    if (refusal) throw refusal;
    const body = await bodyOf(res);
    const err = new ApiError('server', typeof body?.detail === 'string' ? body.detail : `Something went wrong on the computer (HTTP ${res.status})`);
    if (typeof body?.reason === 'string') err.reason = body.reason;
    throw err;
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
export async function expectOk(res: Response): Promise<void> {
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  if (!res.ok) await parse<unknown>(res);
}

export function pushTokens(conn: Connection, method: 'POST' | 'DELETE', token: string): Promise<Response> {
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

/** What the repo declared: tiers lowest first, then roles or duties; an older server sends none. */
export function declarationOf(config: unknown): Declaration {
  const c = (config ?? {}) as { tiers?: unknown; duties?: unknown };
  const duties: Record<string, string | null> = {};
  if (c.duties && typeof c.duties === 'object' && !Array.isArray(c.duties)) {
    for (const [name, tier] of Object.entries(c.duties)) duties[name] = typeof tier === 'string' ? tier : null;
  }
  const tiers = Array.isArray(c.tiers) ? c.tiers.filter((r): r is string => typeof r === 'string') : [];
  return { tiers, roles: rolesOf(config), duties };
}

async function login(conn: Connection): Promise<{ conn: Connection; list: TaskList }> {
  const res = await send(conn, '/login', {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: `token=${encodeURIComponent(conn.token)}`,
  });
  if (res.status === 403) throw new ApiError('unauthorized', 'Token rejected');
  // /login is ahead of the device gate, so the phone's device is minted by this
  // read, and the connection returned must carry it into every request after.
  const tasks = await send(conn, '/api/tasks?status=pending,screened', { headers: apiHeaders(conn, false) });
  const held = withDevice(conn, tasks.headers?.get('x-eyeball-device') ?? undefined);
  try {
    return { conn: held, list: await parse<TaskList>(tasks) };
  } catch (e) {
    if (isApiError(e, 'pending') || isApiError(e, 'denied')) e.conn = held;
    throw e;
  }
}

function withDevice(conn: Connection, device: string | undefined): Connection {
  return device ? { ...conn, device } : conn;
}

/** Log in and prove it with the queue. With no scheme known yet, https is
 * tried first (a dashboard in TLS mode serves nothing else off-machine), and
 * http only when https was unreachable — never after a refusal, so a wrong
 * token is reported as one. Returns the connection that worked, so the
 * caller saves the scheme and later requests skip the probe. */
export async function connect(conn: Connection): Promise<{ conn: Connection; list: TaskList }> {
  if (conn.secure !== undefined) return login(conn);
  try {
    return await login({ ...conn, secure: true });
  } catch (e) {
    if (!isApiError(e, 'unreachable')) throw e;
  }
  return login({ ...conn, secure: false });
}

export interface AgentSession {
  id: string;
  agent: string | null;
  exited: boolean;
  foreground_agent: string | null;
  at_prompt: boolean;
  label: string | null;
  handoff: unknown | null;
  /** How many look at it now. */
  clients?: number;
}

/** A session row as the server sends it; an older server, or the create route, leaves some fields out. */
function sessionOf(row: Partial<AgentSession> & { id: string }): AgentSession {
  return {
    ...row,
    id: row.id,
    agent: row.agent ?? null,
    exited: row.exited === true,
    foreground_agent: row.foreground_agent ?? null,
    at_prompt: row.at_prompt === true,
    label: row.label ?? null,
    handoff: row.handoff ?? null,
  };
}

export async function listTerminalSessions(conn: Connection): Promise<AgentSession[]> {
  const res = await send(conn, '/api/terminal/sessions', { headers: apiHeaders(conn, false) });
  return (await parse<{ sessions: Array<Partial<AgentSession> & { id: string }> }>(res)).sessions.map(sessionOf);
}

export async function openTerminalSession(conn: Connection, unlock?: string): Promise<AgentSession> {
  const res = await send(conn, '/api/terminal/sessions', {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, false), unlock),
  });
  return sessionOf(await parse<Partial<AgentSession> & { id: string }>(res));
}

export async function closeTerminalSession(conn: Connection, id: string, unlock?: string): Promise<void> {
  await expectOk(await send(conn, `/api/terminal/sessions/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    headers: withUnlock(apiHeaders(conn, false), unlock),
  }));
}

/** A one-time ticket for the session's websocket. */
export async function terminalTicket(conn: Connection, id: string, unlock?: string): Promise<string> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/ticket`, {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, false), unlock),
  });
  const ticket = (await parse<{ ticket?: unknown }>(res)).ticket;
  if (typeof ticket !== 'string') throw new ApiError('server', 'The computer did not issue a terminal ticket');
  return ticket;
}

export function terminalSocketUrl(conn: Connection, ticket: string, watching = false): string {
  return `${baseUrl(conn).replace(/^http/, 'ws')}/api/terminal/ws?ticket=${encodeURIComponent(ticket)}${watching ? '&passive=1' : ''}`;
}

/** The origin the server's check expects: it compares the origin's host[:port] with the Host header byte for byte, and
 * the socket stacks leave the scheme's default port (443 secure, 80 plain) out of Host, so the origin leaves it out too. */
function socketOrigin(conn: Connection): string {
  const host = conn.host.includes(':') ? `[${conn.host}]` : conn.host;
  const scheme = conn.secure ? 'https' : 'http';
  const defaultPort = conn.secure ? 443 : 80;
  return conn.port === defaultPort ? `${scheme}://${host}` : `${scheme}://${host}:${conn.port}`;
}

/** What the socket handshake sends: the API cookie, and the origin the server's check expects. */
export function terminalSocketHeaders(conn: Connection): Record<string, string> {
  return { cookie: cookieFor(conn), origin: socketOrigin(conn) };
}

export type TerminalLock = 'none' | 'no_password' | 'required';

export function terminalLockOf(config: unknown): TerminalLock {
  const lock = (config as { terminal_lock?: unknown } | null)?.terminal_lock;
  return lock === 'required' || lock === 'no_password' ? lock : 'none';
}

export interface ServiceRow {
  name: string;
  state: 'up' | 'starting' | 'exited' | 'down';
  url: string | null;
  exit_code: number | null;
}

export async function listServices(conn: Connection): Promise<{ services: ServiceRow[]; error: string | null }> {
  const res = await send(conn, '/api/services', { headers: apiHeaders(conn, false) });
  return parse<{ services: ServiceRow[]; error: string | null }>(res);
}

export async function startService(conn: Connection, name: string, unlock?: string): Promise<void> {
  await expectOk(await send(conn, `/api/services/${encodeURIComponent(name)}/start`, {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, false), unlock),
  }));
}

export async function stopService(conn: Connection, name: string, unlock?: string): Promise<void> {
  await expectOk(await send(conn, `/api/services/${encodeURIComponent(name)}/stop`, {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, false), unlock),
  }));
}

export async function serviceLogs(conn: Connection, name: string, lines = 200): Promise<string> {
  const res = await send(conn, `/api/services/${encodeURIComponent(name)}/logs?lines=${lines}`, { headers: apiHeaders(conn, false) });
  await expectOk(res);
  return res.text();
}

/** `voiceStatus` is why voice is on or off; an older server, or one without --voice, sends none.
 * `voiceReason` names the cause when the status is `error`, if the server knows it. */
export interface TerminalFlags { terminal: boolean; voice: boolean; voiceStatus?: string; voiceReason?: string }

export function terminalFlagsOf(config: unknown): TerminalFlags {
  const c = config as { terminal?: unknown; voice?: unknown; voice_status?: unknown; voice_reason?: unknown } | null;
  const flags: TerminalFlags = { terminal: c?.terminal === true, voice: c?.voice === true };
  if (typeof c?.voice_status === 'string') flags.voiceStatus = c.voice_status;
  if (typeof c?.voice_reason === 'string' && c.voice_reason) flags.voiceReason = c.voice_reason;
  return flags;
}

export function sameFlags(a: TerminalFlags, b: TerminalFlags): boolean {
  return a.terminal === b.terminal && a.voice === b.voice && a.voiceStatus === b.voiceStatus
    && a.voiceReason === b.voiceReason;
}

/** Above the server's own 120 s wait for transcribe, so the server's answer
 * (text or the reason it failed) arrives before the phone gives up. */
export const VOICE_TIMEOUT_MS = 200_000;

export class VoiceUploadError extends Error {
  readonly transcript: string | null;
  readonly reason: string | null;
  constructor(message: string, transcript: string | null, reason: string | null = null) {
    super(message);
    this.name = 'VoiceUploadError';
    this.transcript = transcript;
    this.reason = reason;
  }
}

export async function sendVoiceClip(
  conn: Connection,
  sessionId: string,
  clip: Blob,
  unlock?: string,
): Promise<{ text: string; injected: boolean }> {
  // `proof`: only into a Claude that reports its questions, as with typed text. An older computer ignores it.
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(sessionId)}/voice?proof=1`, {
    method: 'POST',
    headers: withUnlock({ ...apiHeaders(conn, false), 'content-type': 'application/octet-stream' }, unlock),
    body: clip,
  }, VOICE_TIMEOUT_MS, true);
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  const locked = await lockRefusal(res);
  if (locked) throw locked;
  let body: { detail?: unknown; text?: unknown; injected?: unknown; reason?: unknown } = {};
  try {
    body = await res.json();
  } catch {
    // Fall through to the generic message below.
  }
  if (!res.ok) {
    throw new VoiceUploadError(
      typeof body.detail === 'string' ? body.detail : `Something went wrong on the computer (HTTP ${res.status})`,
      typeof body.text === 'string' ? body.text : null,
      typeof body.reason === 'string' ? body.reason : null,
    );
  }
  return { text: typeof body.text === 'string' ? body.text : '', injected: body.injected === true };
}

export type ReplySegment =
  | { kind: 'speak'; text: string; language?: string }
  | { kind: 'code'; n: number; lang: string; text: string }
  | { kind: 'table'; n: number; text: string };

export interface Reply {
  id: string;
  created_at: string;
  segments: ReplySegment[];
  markdown: string;
}

/** One message of the chat with Claude in a terminal. `segments` are there once a text of Claude's is `final`. */
export interface ChatMessage { seq: number; id: string; who: 'owner' | 'claude'; markdown: string; at: string; final: boolean; segments: ReplySegment[] }

/** What Claude asks permission for. `input` is null without the terminal's unlock. `cut`: `input` is not all of it.
 * `answerable`: false when only the terminal can answer. `hidden`: the owner put the card away. */
export interface Question {
  id: string;
  tool: string;
  input: Record<string, unknown> | null;
  cut: boolean;
  answerable: boolean;
  hidden: boolean;
  at: string;
}

export interface ChatPage { chat: string; messages: ChatMessage[]; state: 'working' | 'idle'; questions: Question[]; complete: boolean }

/** In doubt a question is one that cannot be allowed from here. */
function questionOf(q: Partial<Question>): Question {
  return {
    id: q.id!, tool: typeof q.tool === 'string' ? q.tool : '', at: q.at ?? '', hidden: q.hidden === true, cut: q.cut !== false, answerable: q.answerable === true,
    input: typeof q.input === 'object' && q.input !== null && !Array.isArray(q.input) ? q.input : null,
  };
}

/** Beyond every message: such a reading brings the questions only. */
export const ONLY_QUESTIONS = Number.MAX_SAFE_INTEGER;

/** What is new in the chat of a terminal since `after`. `old`: that Eyeball has no chat yet. `gone`: it has not got that terminal. */
export async function getChat(conn: Connection, id: string, after: number, unlock?: string): Promise<ChatPage | 'old' | 'gone'> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/chat?after=${after}`, { headers: withUnlock(apiHeaders(conn, false), unlock) });
  if (res.status === 404) return String(await detailOf(res)).startsWith('no terminal session') ? 'gone' : 'old';
  const page = await parse<ChatPage>(res);
  return { ...page, questions: page.questions.map(questionOf) };
}

/** What a tap sends is waited for longer: a train is slow, and not to know is worse. */
export const TAP_TIMEOUT_MS = 15_000;

async function tap(conn: Connection, path: string, body: object, unlock: string | undefined): Promise<void> {
  await expectOk(await send(conn, path, {
    method: 'POST', headers: withUnlock(apiHeaders(conn, true), unlock), body: JSON.stringify(body),
  }, TAP_TIMEOUT_MS, true));
}

/** Types a message into Claude in that terminal. */
export function sendText(conn: Connection, id: string, text: string, unlock?: string): Promise<void> {
  return tap(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/message`, { text }, unlock);
}

export type Answer = { allow: boolean } | { answers: Record<string, string> };

/** Answers one question of Claude's, and no other. */
export function answerQuestion(conn: Connection, id: string, question: string, answer: Answer, unlock: string): Promise<void> {
  return tap(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/questions/${encodeURIComponent(question)}/answer`, answer, unlock);
}

/** Puts a question's card away on every phone. The question stays open. */
export function hideQuestion(conn: Connection, id: string, question: string, unlock: string): Promise<void> {
  return tap(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/questions/${encodeURIComponent(question)}/hide`, {}, unlock);
}

/** Something Claude left for the owner: a finished reply, or a permission prompt waiting in a session. */
export interface InboxItem {
  id: string;
  kind: 'reply' | 'permission' | 'file';
  session_id: string | null;
  created_at: string;
  first_line: string;
  message: string | null;
  /** A file Claude sent: its repo path, the checkout it lives in, and why it was sent. */
  path: string | null;
  checkout: string | null;
  reason: string | null;
  is_dir: boolean;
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

export type TokenKind = 'owner' | 'tester' | 'probe';

export interface Device {
  id: string;
  name: string;
  kind: TokenKind;
  state: 'pending' | 'allowed' | 'denied';
  /** Too many wrong terminal passwords. */
  locked_out?: boolean;
  user_agent: string;
  first_ip: string;
  last_ip: string;
  created_at: string;
  last_seen: string;
}

export interface DeviceList {
  devices: Device[];
  tokens: Record<TokenKind, boolean>;
}

/** The owner's device list; null when the server has no remote access (404), so there is nothing to approve. */
export async function listDevices(conn: Connection): Promise<DeviceList | null> {
  const res = await send(conn, '/api/devices', { headers: apiHeaders(conn, false) });
  if (res.status === 404) return null;
  return parse<DeviceList>(res);
}

/** One page of the room: `after` 0 is the newest 200, otherwise the oldest 200 after that id. */
export async function getRoom(conn: Connection, after: number): Promise<RoomPage> {
  const res = await send(conn, `/api/room?after=${after}`, { headers: apiHeaders(conn, false) });
  return parse<RoomPage>(res);
}

export async function roomUnread(conn: Connection): Promise<number> {
  const res = await send(conn, '/api/room/unread', { headers: apiHeaders(conn, false) });
  const unread = (await parse<{ unread?: unknown }>(res)).unread;
  return typeof unread === 'number' ? unread : 0;
}

export async function sendRoomMessage(conn: Connection, body: string, secret: boolean): Promise<void> {
  await expectOk(await send(conn, '/api/room/messages', {
    method: 'POST',
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ body, secret }),
  }));
}

/** A 4 MiB note on a phone connection is not a 5 s request. */
const ROOM_VOICE_TIMEOUT_MS = 60_000;

/** The recording as it came off the recorder (AAC in MP4), sent raw. */
export async function sendRoomVoice(conn: Connection, clip: Blob, durationMs: number, secret: boolean): Promise<void> {
  await expectOk(await send(conn, `/api/room/voice?duration_ms=${Math.round(durationMs)}&secret=${secret ? 1 : 0}`, {
    method: 'POST',
    headers: { ...apiHeaders(conn, false), 'content-type': 'audio/mp4' },
    body: clip,
  }, ROOM_VOICE_TIMEOUT_MS));
}

/** What the player needs to fetch a note: the player sends these headers itself, so they are the ones `send` sets by hand. */
export function roomAudioSource(conn: Connection, id: number): { uri: string; headers: Record<string, string> } {
  return {
    uri: `${baseUrl(conn)}/api/room/messages/${id}/audio`,
    headers: { cookie: cookieFor(conn), 'x-eyeball-dashboard': '1' },
  };
}

/** The git-tracked files of the repo, read-only (owner only): of the main checkout, or of `checkout` (one of its worktrees). */
export async function fetchFileTree(conn: Connection, checkout?: string): Promise<FileTree> {
  const route = checkout ? `/api/files/tree?checkout=${encodeURIComponent(checkout)}` : '/api/files/tree';
  return parse<FileTree>(await send(conn, route, { headers: apiHeaders(conn, false) }));
}

export async function fetchFile(conn: Connection, path: string, checkout?: string): Promise<FileContent> {
  return parse<FileContent>(await send(conn, fileQuery('/api/files/content', path, checkout), { headers: apiHeaders(conn, false) }));
}

export async function fetchTaskFiles(conn: Connection, id: number): Promise<TaskFiles> {
  return parse<TaskFiles>(await send(conn, `/api/tasks/${id}/files`, { headers: apiHeaders(conn, false) }));
}

function fileQuery(route: string, path: string, checkout?: string): string {
  let url = `${route}?path=${encodeURIComponent(path)}`;
  if (checkout) url += `&checkout=${encodeURIComponent(checkout)}`;
  return url;
}

/** What an image, audio or video player needs to fetch a file's bytes: the player sends these headers itself, so they are the ones `send` sets by hand. */
export function rawFileSource(conn: Connection, path: string, checkout?: string): { uri: string; headers: Record<string, string> } {
  return {
    uri: `${baseUrl(conn)}${fileQuery('/api/files/raw', path, checkout)}`,
    headers: { cookie: cookieFor(conn), 'x-eyeball-dashboard': '1' },
  };
}

export async function deleteRoomMessage(conn: Connection, id: number): Promise<void> {
  await expectOk(await send(conn, `/api/room/messages/${id}`, { method: 'DELETE', headers: apiHeaders(conn, false) }));
}

export async function markRoomRead(conn: Connection, lastId: number): Promise<void> {
  await expectOk(await send(conn, '/api/room/read', {
    method: 'POST',
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ last_id: lastId }),
  }));
}

/** Owner only: every message and voice note goes. */
export async function clearRoom(conn: Connection): Promise<void> {
  await expectOk(await send(conn, '/api/room', { method: 'DELETE', headers: apiHeaders(conn, false) }));
}

/** Why the server refused an unlock. A wrong password is a 403 here, never a 401: 401 stays "token rejected". */
export type UnlockRefusal = 'wrong' | 'locked_out' | 'too_many' | 'no_password';

export class UnlockRefused extends Error {
  readonly reason: UnlockRefusal;
  /** Tries left before the lock-out, when the server said. */
  readonly remaining: number | null;
  constructor(reason: UnlockRefusal, remaining: number | null = null) {
    super(`unlock refused: ${reason}`);
    this.name = 'UnlockRefused';
    this.reason = reason;
    this.remaining = remaining;
  }
}

/** `backgroundMs`: how long the app may be in the background before it locks. An older computer says nothing: 0, at once. */
export interface Unlocked { token: string; backgroundMs: number }

/** Trade the terminal password for an unlock token (kept in memory only). Throws `UnlockRefused` on a refusal. */
export async function unlockTerminal(conn: Connection, password: string): Promise<Unlocked> {
  const res = await send(conn, '/api/terminal/unlock', {
    method: 'POST',
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ password }),
  }, TAP_TIMEOUT_MS);
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  // A phone that is not let in says nothing about the password.
  const refusal = await deviceRefusal(res);
  if (refusal) throw refusal;
  let body: { detail?: unknown; token?: unknown; background_seconds?: unknown; remaining?: unknown; locked_out?: unknown; no_password?: unknown } = {};
  try {
    body = await res.json();
  } catch {
    // Handled by the status below.
  }
  if (res.status === 423 || body.locked_out === true) throw new UnlockRefused('locked_out');
  if (res.status === 429) throw new UnlockRefused('too_many');
  if (body.no_password === true) throw new UnlockRefused('no_password');
  if (res.status === 403 && (typeof body.remaining === 'number' || body.detail === 'wrong password')) {
    throw new UnlockRefused('wrong', typeof body.remaining === 'number' ? body.remaining : null);
  }
  if (!res.ok) throw new ApiError('server', typeof body.detail === 'string' ? body.detail : `Something went wrong on the computer (HTTP ${res.status})`);
  if (typeof body.token !== 'string') throw new ApiError('server', 'The computer did not issue an unlock token');
  const { token, background_seconds: seconds } = body;
  return { token, backgroundMs: typeof seconds === 'number' && seconds > 0 ? seconds * 1000 : 0 };
}

/** Lock the terminal again on that server; the token goes in the header. */
export async function lockTerminal(conn: Connection, token: string): Promise<void> {
  await expectOk(await send(conn, '/api/terminal/lock', {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, false), token),
  }));
}
