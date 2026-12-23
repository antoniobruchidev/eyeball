import type { TerminalLock } from './api';
import { saveDevice, saveSecure, saveToken, serverKey, type Server } from './servers';
import type { PollFailure, ServerStatus, ServerSummary } from './serverStatus';
import type { Connection } from './types';

/** `running_elsewhere`: serving, but started outside the repo manager. */
const STATES = ['running', 'running_elsewhere', 'starting', 'stopped', 'failed', 'missing', 'not_set_up'] as const;
export type RepoState = (typeof STATES)[number];

/** One repo as its computer's manager lists it. */
export interface RepoRow {
  /** Its name in the manager's routes, unique on that computer. */
  slug: string;
  /** Null before the repo was set up. */
  server_id: string | null;
  name: string;
  state: RepoState;
  port: number | null;
  secure: boolean;
  /** Whether other devices reach it at all. */
  remote: boolean;
  /** Null: the manager's own host. */
  host: string | null;
  to_check: number | null;
  failed: number | null;
  hooks: 'ok' | 'old';
  /** It runs another version of eyeball than the manager. */
  outdated: boolean;
  log: string[];
}

export interface RepoList {
  machine: { id: string; name: string; terminal_lock: TerminalLock };
  repos: RepoRow[];
}

/** A device secret this phone had for a single repo, and the host it was for: it may go nowhere else. */
export interface OldSecret { serverId: string; secret: string; host: string }

/** A computer paired by its repo manager: `conn` is the manager's, and its token and device hold for every repo. */
export interface Computer {
  /** The manager's `machine.id`, or a `waitingId` until it lets this phone in and says who it is. Public, so it proves nothing. */
  id: string;
  name: string;
  conn: Connection;
  repos: RepoRow[];
  /** When the manager last gave its list; 0 for never. */
  seenAt: number;
  old: OldSecret[];
  /** Server ids of repos that were single before, and may still hold this phone's push token. */
  buzzes: string[];
}

export interface State { singles: Server[]; computers: Computer[] }

/** What is known this launch about reaching a computer. */
export interface Access {
  status: ServerStatus | undefined;
  /** Whether its repos may be contacted: the manager has let this phone in, and nothing since says otherwise. */
  open: boolean;
  lock: TerminalLock | null;
}

/** A computer as the screens see it. `status` is undefined before the first answer of this launch. */
export type ComputerView = Computer & { status: ServerStatus | undefined; terminalLock: TerminalLock | null };

const ID = /^[A-Za-z0-9_-]{1,64}$/;
const SERVER_ID = /^[A-Za-z0-9._-]{1,64}$/;
/** Far longer than any real one, as one refused row makes the whole list unreadable; it still fits a storage entry. */
const SLUG = /^[a-z0-9][a-z0-9_-]{0,999}$/;
const HOST = /^[A-Za-z0-9._:-]{1,253}$/;
const NAME_MAX = 60;
/** The server refuses a longer one, and with it the whole request. */
const SECRET_MAX = 200;
/** `seenAt` is kept to the minute, or every poll would change (and store) something. */
const SEEN_STEP_MS = 60_000;

export const validMachineId = (id: unknown): id is string => typeof id === 'string' && ID.test(id);
export const plainHost = (host: string): boolean => HOST.test(host);
const plainPort = (p: unknown): p is number => typeof p === 'number' && Number.isInteger(p) && p > 0 && p < 65536;
const sameHost = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();
export const sameSpot = (a: Connection, b: Connection) => sameHost(a.host, b.host) && a.port === b.port;

/** A name from outside as one short line: no line breaks, and nothing that turns the text around it. */
export function cleanName(name: unknown, fallback: string): string {
  if (typeof name !== 'string') return fallback;
  const line = name.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]+/gu, ' ').trim();
  return [...line].slice(0, NAME_MAX).join('') || fallback;
}

/** A row of the manager's list, or of the stored one, which holds fewer fields. Null without a usable slug;
 * an address that is not a plain host and port reads as no address. */
export function rowOf(value: unknown): RepoRow | null {
  const r = (value ?? {}) as Record<string, unknown>;
  if (typeof r.slug !== 'string' || !SLUG.test(r.slug)) return null;
  const count = (n: unknown) => (typeof n === 'number' ? n : null);
  const badHost = r.host !== null && r.host !== undefined && !(typeof r.host === 'string' && plainHost(r.host));
  return {
    slug: r.slug,
    server_id: typeof r.server_id === 'string' && SERVER_ID.test(r.server_id) ? r.server_id : null,
    name: cleanName(r.name, r.slug),
    // An unknown state is not a running one.
    state: STATES.find((s) => s === r.state) ?? 'stopped',
    port: plainPort(r.port) && !badHost ? r.port : null,
    secure: r.secure === true,
    remote: r.remote === true,
    host: typeof r.host === 'string' && !badHost ? r.host : null,
    to_check: count(r.to_check),
    failed: count(r.failed),
    hooks: r.hooks === 'old' ? 'old' : 'ok',
    outdated: r.outdated === true,
    log: Array.isArray(r.log) ? r.log.filter((l): l is string => typeof l === 'string') : [],
  };
}

export const isRunning = (r: { state?: RepoState }) => r.state === 'running' || r.state === 'running_elsewhere';

/** Running, and with an eyeball that knows the computer's devices. */
const runsCurrent = (r: RepoRow) => isRunning(r) && !r.outdated;

/** How to reach a repo of a computer: the list says where, the computer says with what. Null when it has no address. */
export function repoConnection(c: Computer, r: RepoRow): Connection | null {
  if (r.server_id === null || r.port === null || !r.remote) return null;
  return { ...c.conn, host: r.host ?? c.conn.host, port: r.port, secure: r.secure };
}

const replaceComputer = (state: State, c: Computer): State =>
  ({ ...state, computers: state.computers.map((x) => (x.id === c.id ? c : x)) });

/** Moves the single repos that this computer lists under it: the same server id at the same host. The id alone
 * proves nothing, since testers know it. Neither does a list that puts it at another host than its own manager's:
 * such a repo moves only as `proven`. One without an address yet stays, or it could not be opened at all. */
function absorb(state: State, id: string, proven?: string): State {
  const c = state.computers.find((x) => x.id === id);
  if (!c) return state;
  const listed = c.repos.flatMap((r) => {
    const conn = repoConnection(c, r);
    return conn && (sameHost(conn.host, c.conn.host) || r.server_id === proven) ? [{ id: r.server_id, host: conn.host }] : [];
  });
  const moves = state.singles.filter((s) => s.id !== null && listed.some((r) => r.id === s.id && sameHost(r.host, s.conn.host)));
  if (moves.length === 0) return state;
  const old = [...c.old];
  for (const s of moves) {
    const secret = s.conn.device;
    if (!secret || secret === c.conn.device || secret.length > SECRET_MAX) continue;
    // Two repos may have shared one secret; it is done with only when both are.
    const o = { serverId: s.id!, secret, host: s.conn.host };
    if (!old.some((x) => oldKey(x) === oldKey(o))) old.push(o);
  }
  const buzzes = [...new Set([...c.buzzes, ...moves.map((s) => s.id!)])];
  return replaceComputer({ ...state, singles: state.singles.filter((s) => !moves.includes(s)) }, { ...c, old, buzzes });
}

/** The repo `serverId` of a computer said so itself, at the address on the list and to the computer's own token. */
export const moveProven = (state: State, id: string, serverId: string): State => absorb(state, id, serverId);

/** Adds a scanned computer, or gives a known one its new connection. The device secret known so far is kept for
 * the same host only. Whether a known computer may change its host is for the person to say: see `scanKind`. */
export function mergeComputer(before: State, scanned: Computer): State {
  // It may have been waiting at that address, not yet known by its id.
  const state = { ...before, computers: before.computers.filter((c) => !isWaitingId(c.id) || !sameSpot(c.conn, scanned.conn)) };
  const known = state.computers.find((c) => c.id === scanned.id);
  if (!known) return absorb({ ...state, computers: [...state.computers, scanned] }, scanned.id);
  let conn = scanned.conn;
  if (sameHost(known.conn.host, conn.host)) {
    const device = conn.device ?? known.conn.device;
    conn = { ...conn, ...(device ? { device } : {}), secure: known.conn.secure || conn.secure };
  }
  return absorb(replaceComputer(state, { ...scanned, conn, old: known.old, buzzes: known.buzzes }), scanned.id);
}

/** Stands in for the id of a computer that has not let this phone in: it cannot say who it is. The dot keeps it
 * apart from every machine id. */
const waitingId = (conn: Connection) => `waiting.${conn.host.toLowerCase().replace(/[^a-z0-9.-]/g, '_')}.${conn.port}`;
export const isWaitingId = (id: string) => id.startsWith('waiting.');

/** Keeps a computer that has yet to let this phone in. One already at that address stays as it is, with the new connection. */
export function addWaiting(state: State, conn: Connection): State {
  const known = state.computers.find((c) => sameSpot(c.conn, conn));
  if (known) return replaceComputer(state, { ...known, conn });
  const c: Computer = { id: waitingId(conn), name: conn.host, conn, repos: [], seenAt: 0, old: [], buzzes: [] };
  return { ...state, computers: [...state.computers, c] };
}

export function removeComputer(state: State, id: string): State {
  return { ...state, computers: state.computers.filter((c) => c.id !== id) };
}

/** `again`: a known computer at its host. `moved`: a known id at another host, which may be a trap. `downgrade`:
 * a known one that would go from https to http, which is never done. */
export type ScanKind = 'new' | 'again' | 'moved' | 'downgrade';

export function scanKind(computers: Computer[], id: string, conn: Connection): ScanKind {
  const known = computers.find((c) => c.id === id);
  if (!known) return 'new';
  if (!sameHost(known.conn.host, conn.host)) return 'moved';
  return known.conn.secure && !conn.secure ? 'downgrade' : 'again';
}

/** What adding a scanned computer does. `replaces`: the id of the one known at that very address, which has
 * another identity by now. The address decides that and never an id, as anyone can claim one. */
export interface ScanPlan { kind: ScanKind; replaces: string | null }

export function scanPlan(computers: Computer[], id: string, conn: Connection): ScanPlan {
  const there = computers.find((c) => c.id !== id && !isWaitingId(c.id) && sameSpot(c.conn, conn));
  const kind = losesHttps(computers, conn) ? 'downgrade' : scanKind(computers, id, conn);
  return { kind, replaces: there?.id ?? null };
}

/** Whether a link would take a computer known by https to http, as far as its address tells before anyone is asked. */
export function losesHttps(computers: Computer[], conn: Connection): boolean {
  return !conn.secure && computers.some((c) => c.conn.secure && sameSpot(c.conn, conn));
}

/** The device secret to show a manager that is scanned again, so it need not let the phone in twice. */
export function knownDevice(computers: Computer[], conn: Connection): string | undefined {
  const here = computers.filter((c) => sameHost(c.conn.host, conn.host));
  const known = here.find((c) => c.conn.port === conn.port) ?? (here.length === 1 ? here[0] : undefined);
  return known?.conn.secure && !conn.secure ? undefined : known?.conn.device;
}

/** Takes the manager's list for computer `id`, whose id changes if it was waiting to say who it is. Null when the
 * answer is from another computer, or from a known one that needs the person's word first. */
export function takeList(state: State, id: string, list: RepoList, now: number): { state: State; id: string } | null {
  const c = state.computers.find((x) => x.id === id);
  if (!c) return null;
  const machine = list.machine;
  if (isWaitingId(id)) {
    const rest = removeComputer(state, id);
    const kind = scanKind(rest.computers, machine.id, c.conn);
    if (kind === 'moved' || kind === 'downgrade') return null;
    return { id: machine.id, state: mergeComputer(rest, scannedComputer(c.conn, list, now)) };
  }
  if (machine.id !== id) return null;
  const repos = JSON.stringify(list.repos) === JSON.stringify(c.repos) ? c.repos : list.repos;
  const same = repos === c.repos && machine.name === c.name && now - c.seenAt < SEEN_STEP_MS;
  return { id, state: absorb(same ? state : replaceComputer(state, { ...c, name: machine.name, repos, seenAt: now }), id) };
}

export function scannedComputer(conn: Connection, list: RepoList, now: number): Computer {
  return { id: list.machine.id, name: list.machine.name, conn, repos: list.repos, seenAt: now, old: [], buzzes: [] };
}

/** What follows from the manager's answer, or from none. Only a list opens the repos; a refusal closes them, and
 * being out of reach afterwards does not open them again. */
export function nextAccess(prev: Access | undefined, result: 'ok' | PollFailure['kind'], lock: TerminalLock | null = null): Access {
  if (result === 'ok') return { status: 'ok', open: true, lock };
  const kept = { open: prev?.open ?? true, lock: prev?.lock ?? null };
  switch (result) {
    case 'unauthorized': return { ...kept, status: 'rejected', open: false };
    case 'pending': return { ...kept, status: 'waiting', open: false };
    case 'denied': return { ...kept, status: 'denied', open: false };
    case 'unreachable': return { ...kept, status: 'offline' };
    case 'other': return { ...kept, status: prev?.status ?? 'offline' };
  }
}

const sameConnection = (a: Connection, b: Connection) =>
  a.host === b.host && a.port === b.port && a.token === b.token && a.secure === b.secure && a.device === b.device;

/** The scheme and the device can change by the very answer that is awaited; host, port and token make it another connection. */
export const sameLogin = (a: Connection, b: Connection) => a.host === b.host && a.port === b.port && a.token === b.token;

/** The keys that no longer stand for the same repo, whose counts and role must go, and those that are only not
 * contacted any more, whose counts are out of date. */
export function changedKeys(before: Server[], after: Server[]): { gone: string[]; off: string[] } {
  const gone: string[] = [];
  const off: string[] = [];
  const now = new Map(after.map((s) => [serverKey(s), s]));
  for (const was of before) {
    const key = serverKey(was);
    const s = now.get(key);
    if (!s || s.computer !== was.computer || s.slug !== was.slug) gone.push(key);
    else if (s.off && !was.off) off.push(key);
  }
  return { gone, off };
}

/** Which repo of which computer a key belongs to. */
export type KeyHolders = ReadonlyMap<string, string>;
const holder = (computer: string, slug: string) => `${computer} ${slug}`;

/** The holders after `servers` were listed. Those of a computer that is gone are free again. */
export function keyHolders(before: KeyHolders, computers: Computer[], servers: Server[]): KeyHolders {
  const next = new Map([...before].filter(([, h]) => computers.some((c) => h.startsWith(`${c.id} `))));
  for (const s of servers) if (s.computer) next.set(serverKey(s), holder(s.computer, s.slug!));
  return next;
}

/** The key for a single repo at `conn` that says it is `id`: undefined for the id itself, else one by its address.
 * An id proves nothing, so it gives no one the place of another entry, in this launch or, being stored, the next. */
export function singleKey(state: State, holders: KeyHolders, conn: Connection, id: string): string | undefined {
  const own = state.singles.find((s) => s.id === id);
  const others = new Set(state.singles.filter((s) => s !== own && !(s.id === null && sameSpot(s.conn, conn))).map(serverKey));
  if (own && own.key === undefined) return undefined;
  const claimed = holders.has(id) || others.has(id) || state.computers.some((c) => c.repos.some((r) => r.server_id === id));
  // An id that looks like a key of another kind could be the key of an entry to come.
  if (!claimed && SERVER_ID.test(id)) return undefined;
  let key = `${conn.host}:${conn.port}`;
  while (others.has(key) || holders.has(key)) key += '~';
  return key;
}

/** Every repo with an address: the single ones, then each computer's. `prev` is the last such list; what did not
 * change is the same object as there, because the screens compare connections by identity.
 *
 * Each has a key of its own, as two can have one server id. A single repo keeps the key it has. A computer's repo
 * keeps the key it had this launch, or takes over that of the single repo it was; a new one gets its id if that is
 * free. `holders` are the keys that repos of computers had this launch: none goes to another, even while its repo is
 * off the list, or an open page would send what is typed there to someone else. */
export function listServers(state: State, access: Record<string, Access>, prev: Server[], holders: KeyHolders = new Map()): Server[] {
  const taken = new Set(state.singles.map(serverKey));
  const left = prev.filter((p) => !p.computer && p.id !== null && !taken.has(serverKey(p)));
  const rows = state.computers.flatMap((c) => c.repos.flatMap((r) => {
    const conn = repoConnection(c, r);
    return conn ? [{ c, r, conn, id: r.server_id!, was: prev.find((p) => p.computer === c.id && p.slug === r.slug) }] : [];
  }));
  const keys = new Map<(typeof rows)[number], string>();
  const give = (row: (typeof rows)[number], key: string) => {
    if (keys.has(row) || taken.has(key) || (holders.get(key) ?? holder(row.c.id, row.r.slug)) !== holder(row.c.id, row.r.slug)) return;
    keys.set(row, key);
    taken.add(key);
  };
  for (const x of rows) if (holders.has(x.id)) give(x, x.id);
  for (const p of left) {
    const here = rows.filter((x) => x.id === p.id && sameHost(x.conn.host, p.conn.host));
    const heir = here.find((x) => x.conn.port === p.conn.port) ?? here[0];
    if (heir) give(heir, serverKey(p));
  }
  for (const x of rows) if (x.was && x.was.id === x.id) give(x, serverKey(x.was));
  for (const x of rows) {
    give(x, x.id);
    for (let key = `${x.id}@${x.c.id}.${x.r.slug}`; !keys.has(x); key += '~') give(x, key);
  }
  const next = [...state.singles, ...rows.map((x): Server => {
    const { c, r, was } = x;
    const off = !isRunning(r) || !access[c.id]?.open;
    const conn = was && sameConnection(was.conn, x.conn) ? was.conn : x.conn;
    const key = keys.get(x)!;
    if (was && was.conn === conn && was.key === key && was.id === x.id && was.project === r.name && was.state === r.state && !!was.off === off) return was;
    return { id: x.id, project: r.name, conn, key, computer: c.id, slug: r.slug, state: r.state, ...(off ? { off: true as const } : {}) };
  })];
  return next.length === prev.length && next.every((s, i) => s === prev[i]) ? prev : next;
}

/** Whose connection `conn` is: the very object, or failing that (it was replaced while a request was on its way) the same address. */
function ownerOf(state: State, servers: Server[], conn: Connection): { computer: Computer; manager: boolean } | 'single' | null {
  const ofServer = (s: Server) => {
    const computer = state.computers.find((c) => c.id === s.computer);
    return computer ? { computer, manager: false } : 'single';
  };
  const manager = state.computers.find((c) => c.conn === conn);
  if (manager) return { computer: manager, manager: true };
  const server = servers.find((s) => s.conn === conn);
  if (server) return ofServer(server);
  const at = state.computers.find((c) => sameSpot(c.conn, conn));
  if (at) return { computer: at, manager: true };
  const there = servers.filter((s) => sameSpot(s.conn, conn));
  const like = there.find((s) => s.conn.token === conn.token) ?? there[0];
  return like ? ofServer(like) : null;
}

/** The computer whose repo (not whose manager) `conn` belongs to. */
export function repoOwner(state: State, servers: Server[], conn: Connection): Computer | null {
  const owner = ownerOf(state, servers, conn);
  return owner && owner !== 'single' && !owner.manager ? owner.computer : null;
}

const setConnection = (state: State, c: Computer, conn: Connection): State => replaceComputer(state, { ...c, conn });
const setSingles = (state: State, singles: Server[] | null): State | null => singles && { ...state, singles };

/** Saves a device secret an answer carried, by the rules of `saveDevice`. A computer has one secret, which only its
 * manager gives. Null, here and below, when nothing changes. */
export function keepDevice(state: State, servers: Server[], conn: Connection, secret: string): State | null {
  const owner = ownerOf(state, servers, conn);
  if (owner === 'single') return setSingles(state, saveDevice(state.singles, conn, secret));
  if (!owner?.manager) return null;
  const held = owner.computer.conn;
  if (held.device === secret || (held.device !== undefined && held.device !== conn.device)) return null;
  return setConnection(state, owner.computer, { ...held, device: secret });
}

/** Saves that an http address answers only https by now. Never the other way. A repo of a computer is as the list says. */
export function keepSecure(state: State, servers: Server[], conn: Connection): State | null {
  const owner = ownerOf(state, servers, conn);
  if (owner === 'single') return setSingles(state, saveSecure(state.singles, conn));
  if (!owner?.manager || owner.computer.conn.secure) return null;
  return setConnection(state, owner.computer, { ...owner.computer.conn, secure: true });
}

/** Saves a rotated owner token. A repo of a computer rotates the computer's. */
export function keepToken(state: State, servers: Server[], conn: Connection, token: string): State | null {
  const owner = ownerOf(state, servers, conn);
  if (owner === 'single') return setSingles(state, saveToken(state.singles, conn, token));
  return owner && setConnection(state, owner.computer, { ...owner.computer.conn, token });
}

/** What tells old secrets apart: two repos may have had the same one. */
export const oldKey = (o: OldSecret) => `${o.serverId} ${o.secret}`;

/** The old secrets to show the manager now, so it can drop this phone's old records. Null when there is nothing new
 * to say: `sent` are those already shown this launch by `oldKey`, and whether their repo ran then.
 *
 * Only to the host they were for. A repo that still runs an older eyeball does not know the computer's devices: with
 * its old record gone it would also drop the phone's push token and fall silent, so its secret waits for the update.
 * One of a repo that does not run is shown, and again once it does, as the repo brings its records along then. */
export function secretsToSend(
  c: Computer, sent: ReadonlyMap<string, boolean>,
): { secrets: string[]; shown: OldSecret[]; done: OldSecret[] } | null {
  const mine = c.old.filter((o) => sameHost(o.host, c.conn.host));
  const some = (o: OldSecret, is: (r: RepoRow) => boolean) => c.repos.some((r) => r.server_id === o.serverId && is(r));
  const held = new Set(mine.filter((o) => some(o, (r) => isRunning(r) && r.outdated)).map((o) => o.secret));
  const shown = mine.filter((o) => !held.has(o.secret));
  const done = shown.filter((o) => some(o, runsCurrent));
  if (shown.every((o) => sent.has(oldKey(o)) && (sent.get(oldKey(o)) || !done.includes(o)))) return null;
  return { secrets: [...new Set(shown.map((o) => o.secret))], shown, done };
}

export function dropOld(state: State, id: string, done: OldSecret[]): State {
  const c = state.computers.find((x) => x.id === id);
  const gone = new Set(done.map(oldKey));
  return c?.old.some((o) => gone.has(oldKey(o))) ? replaceComputer(state, { ...c, old: c.old.filter((o) => !gone.has(oldKey(o))) }) : state;
}

/** The repos to ask to forget this phone's push token, now that the computer has it. One with an older eyeball
 * does not read the computer's, and would stop buzzing. */
export function buzzesToDrop(c: Computer): RepoRow[] {
  return c.repos.filter((r) => r.server_id !== null && c.buzzes.includes(r.server_id) && runsCurrent(r));
}

export function dropBuzz(state: State, id: string, serverId: string): State {
  const c = state.computers.find((x) => x.id === id);
  return c?.buzzes.includes(serverId) ? replaceComputer(state, { ...c, buzzes: c.buzzes.filter((b) => b !== serverId) }) : state;
}

/** The entry a buzz means: it names only a server id, and a computer's repo goes before a single one. */
export function serverOfBuzz(servers: Server[], id: string): Server | null {
  return servers.find((s) => s.id === id && s.computer) ?? servers.find((s) => s.id === id) ?? null;
}

/** What one entry of the terminal password opens. `host` is whose password it is; `away`: the manager is known to be out of reach. */
export interface UnlockGroup { host: string; label: string; manager: Connection | null; away: boolean; conns: Connection[] }

/** For a computer, its manager and its running repos, also one with an address of its own: the manager vouches for
 * them. Repos known to be silent are left out, except the one that is wanted. For a single repo, those of its host. */
export function unlockGroup(
  servers: Server[], computers: (Computer & { status?: ServerStatus })[], summaries: Record<string, ServerSummary>, wanted: Connection,
): UnlockGroup {
  const owner = ownerOf({ singles: [], computers }, servers, wanted);
  if (owner === null || owner === 'single') {
    const conns = servers.filter((s) => !s.computer && s.conn.host === wanted.host).map((s) => s.conn);
    return { host: wanted.host, label: wanted.host, manager: null, away: false, conns };
  }
  const c = owner.computer;
  const away = computers.find((x) => x.id === c.id)?.status === 'offline';
  const conns = servers
    .filter((s) => s.computer === c.id && !s.off && (summaries[serverKey(s)]?.status !== 'offline' || sameSpot(s.conn, wanted)))
    .map((s) => s.conn);
  return { host: c.conn.host, label: c.name === c.conn.host ? c.name : `${c.name} · ${c.conn.host}`, manager: c.conn, away, conns };
}
