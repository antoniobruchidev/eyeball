import {
  ApiError, apiHeaders, expectOk, isApiError, landedOnLogin, parse, pushTokens, send, settledConnection, terminalLockOf,
  withUnlock,
} from './api';
import { cleanName, rowOf, validMachineId, type RepoList, type RepoRow } from './computers';
import type { Connection } from './types';

export { unregisterPush } from './api';

const NOT_A_MANAGER = 'Update Eyeball on the computer, then scan again: what answered there is not its repo manager, or an older one';

/** The computer and its repos, or null for anything else. One bad row spoils the list: left out, that repo would seem removed. */
function repoListOf(body: unknown): RepoList | null {
  const { machine, repos } = (body ?? {}) as { machine?: { id?: unknown; name?: unknown } | null; repos?: unknown };
  if (!validMachineId(machine?.id) || !Array.isArray(repos)) return null;
  const rows: RepoRow[] = [];
  for (const value of repos) {
    const row = rowOf(value);
    if (!row) return null;
    if (!rows.some((r) => r.slug === row.slug)) rows.push(row);
  }
  return { machine: { id: machine.id, name: cleanName(machine.name, 'Computer'), terminal_lock: terminalLockOf(machine) }, repos: rows };
}

/** What the manager at `conn` lists. An answer that is no such list is a `server` error, so it changes nothing. */
export async function listRepos(conn: Connection): Promise<RepoList> {
  const res = await send(conn, '/api/repos', { headers: apiHeaders(conn, false) });
  if (res.status === 404) throw new ApiError('server', NOT_A_MANAGER);
  // `parse` takes any page for the login page. Here the address decides, where it is known.
  if (!res.ok || landedOnLogin(res.url) || !res.url) return checked(await parse<unknown>(res));
  return checked(await res.json().catch(() => null));
}

function checked(body: unknown): RepoList {
  const list = repoListOf(body);
  if (!list) throw new ApiError('server', NOT_A_MANAGER);
  return list;
}

/** First contact with a scanned computer: the connection to save, and its list. When the owner still has to let the
 * phone in, the error carries that connection. */
export async function openComputer(link: Connection): Promise<{ conn: Connection; list: RepoList }> {
  try {
    const list = await listRepos(link);
    return { conn: settledConnection(link), list };
  } catch (e) {
    if (isApiError(e, 'pending')) e.conn = settledConnection(link);
    throw e;
  }
}

/** The manager answers once the repo has really stopped, which it waits for up to 45 s. */
const ACTION_TIMEOUT_MS = 60_000;

function act(conn: Connection, slug: string, action: string, body: object, unlock?: string): Promise<Response> {
  return send(conn, `/api/repos/${encodeURIComponent(slug)}/${action}`, {
    method: 'POST',
    headers: withUnlock(apiHeaders(conn, true), unlock),
    body: JSON.stringify(body),
  }, ACTION_TIMEOUT_MS);
}

export async function startRepo(conn: Connection, slug: string, unlock?: string): Promise<void> {
  await expectOk(await act(conn, slug, 'start', {}, unlock));
}

/** Not done: that many open terminals would end with it, null when nobody knows. Ask, then `confirm`. */
export type Stopped = { done: true } | { done: false; sessions: number | null };

async function stopping(res: Response): Promise<Stopped> {
  if (res.status === 409) {
    const body = await res.clone().json().catch(() => null) as { sessions?: unknown } | null;
    if (body && 'sessions' in body) return { done: false, sessions: typeof body.sessions === 'number' ? body.sessions : null };
  }
  await expectOk(res);
  return { done: true };
}

export async function stopRepo(conn: Connection, slug: string, confirm: boolean, unlock?: string): Promise<Stopped> {
  return stopping(await act(conn, slug, 'stop', { confirm }, unlock));
}

export async function restartRepo(conn: Connection, slug: string, confirm: boolean, unlock?: string): Promise<Stopped> {
  return stopping(await act(conn, slug, 'restart', { confirm }, unlock));
}

/** The server takes this many at once. */
const SECRETS_AT_ONCE = 100;

/** Shows the manager the secrets this phone had before, so that it drops those devices. False from an older one that can't. */
export async function replaceDevices(conn: Connection, secrets: string[]): Promise<boolean> {
  for (let i = 0; i < secrets.length; i += SECRETS_AT_ONCE) {
    const res = await send(conn, '/api/devices/replace', {
      method: 'POST',
      headers: apiHeaders(conn, true),
      body: JSON.stringify({ secrets: secrets.slice(i, i + SECRETS_AT_ONCE) }),
    });
    if (res.status === 404) return false;
    await expectOk(res);
  }
  return true;
}

/** Asks the computer to buzz this phone for all its repos. False from an older manager that can't. */
export async function registerPush(conn: Connection, token: string): Promise<boolean> {
  const res = await pushTokens(conn, 'POST', token);
  if (res.status === 404) return false;
  await expectOk(res);
  return true;
}
