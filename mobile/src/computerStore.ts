import * as SecureStore from 'expo-secure-store';
import { validConnection } from './connection';
import { cleanName, isWaitingId, rowOf, sameSpot, validMachineId, type Computer, type OldSecret, type State } from './computers';
import { loadServers, saveServers } from './servers';

export interface Secure {
  get(key: string): Promise<string | null>;
  set(key: string, value: string): Promise<void>;
  del(key: string): Promise<void>;
}

/** Some secure stores refuse more than 2048 bytes in one entry. */
const ENTRY_BYTES = 2000;
/** Each computer has a place of its own, found by trying them all: a list of them would be one entry to lose them all by. */
export const MAX_COMPUTERS = 16;

/** The lists of a computer, each cut into entries: its repos, the old secrets, and `buzzes`. */
const KINDS = ['r', 'o', 'b'] as const;
type Pieces = Record<(typeof KINDS)[number], string[]>;
/** The two places for a computer's lists: a change is written to the one not in use, and the head then points to it. */
type Side = 'a' | 'b';
interface Written { head: string | null; side: Side; pieces: Pieces | null }

const headKey = (slot: number) => `eyeball.computer.${slot}`;
const pieceKey = (slot: number, side: Side, kind: string, n: number) => `${headKey(slot)}.${side}${kind}${n}`;

function utf8Length(text: string): number {
  let n = 0;
  for (const ch of text) {
    const c = ch.codePointAt(0)!;
    n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
  }
  return n;
}

/** JSON arrays that hold `items` in order, each within one entry. */
function pack(items: unknown[]): string[] {
  const out: string[] = [];
  let open: string[] = [];
  let bytes = 2;
  for (const item of items.map((i) => JSON.stringify(i))) {
    const more = utf8Length(item) + 1;
    if (open.length > 0 && bytes + more > ENTRY_BYTES) {
      out.push(`[${open.join(',')}]`);
      open = [];
      bytes = 2;
    }
    open.push(item);
    bytes += more;
  }
  if (open.length > 0) out.push(`[${open.join(',')}]`);
  return out;
}

/** Without what changes all the time or is of no use while the computer is out of reach. */
function piecesOf(c: Computer): Pieces {
  const rows = c.repos.map(({ slug, server_id, name, state, port, secure, remote, host }) =>
    ({ slug, server_id, name, state, port, secure, remote, host }));
  return { r: pack(rows), o: pack(c.old), b: pack(c.buzzes) };
}

function parsed(raw: string | null): unknown {
  try {
    return raw === null ? null : JSON.parse(raw);
  } catch {
    return null;
  }
}

const count = (n: unknown) => (typeof n === 'number' && n > 0 ? Math.min(n, 1000) : 0);

function oldSecret(v: unknown): OldSecret | null {
  const o = (v ?? {}) as Record<string, unknown>;
  return typeof o.serverId === 'string' && typeof o.secret === 'string' && typeof o.host === 'string'
    ? { serverId: o.serverId, secret: o.secret, host: o.host } : null;
}

const present = <T>(v: T | null): v is T => v !== null;

/** The paired computers in the phone's secure store. A write that fails or is cut short leaves the old state of a
 * computer or its new one, and a damaged entry loses only what is in it. */
export class ComputerStore {
  private slots = new Map<string, number>();
  private written = new Map<number, Written>();
  /** Places that could not be read this launch: not to be written over. */
  private shut = new Set<number>();

  constructor(private secure: Secure) {}

  async load(): Promise<Computer[]> {
    const all = await Promise.all(Array.from({ length: MAX_COMPUTERS }, (_, slot) => this.read(slot)));
    return all.filter(present);
  }

  private async read(slot: number): Promise<Computer | null> {
    let head: string | null;
    try {
      head = await this.secure.get(headKey(slot));
    } catch {
      this.shut.add(slot);
      return null;
    }
    const h = (parsed(head) ?? {}) as Record<string, unknown>;
    const conn = validConnection(h.conn);
    if (typeof h.id !== 'string' || !(validMachineId(h.id) || isWaitingId(h.id)) || !conn || this.slots.has(h.id)) return null;
    this.slots.set(h.id, slot);
    const side: Side = h.side === 'b' ? 'b' : 'a';
    const counts = Array.isArray(h.pieces) ? h.pieces.map(count) : [];
    let whole = true;
    const lists = await Promise.all(KINDS.map((kind, k) => Promise.all(Array.from({ length: counts[k] ?? 0 }, async (_, n) => {
      const raw = await this.secure.get(pieceKey(slot, side, kind, n)).catch(() => null);
      const list = parsed(raw);
      if (raw === null || !Array.isArray(list)) whole = false;
      return { raw: raw ?? '', list: Array.isArray(list) ? list : [] };
    }))));
    const [r, o, b] = lists.map((pieces) => pieces.map((p) => p.raw));
    this.written.set(slot, { head, side, pieces: whole ? { r, o, b } : null });
    await this.sweep(slot, side, counts).catch(() => {});
    const [repos, old, buzzes] = lists.map((pieces) => pieces.flatMap((p) => p.list as unknown[]));
    return {
      id: h.id,
      name: cleanName(h.name, conn.host),
      conn,
      repos: repos.map(rowOf).filter(present),
      seenAt: typeof h.seenAt === 'number' ? h.seenAt : 0,
      old: old.map(oldSecret).filter(present),
      buzzes: buzzes.filter((v): v is string => typeof v === 'string'),
    };
  }

  /** Deletes the entries beyond those in use: what a failed clean-up or a write cut short left behind. */
  private async sweep(slot: number, side: Side, counts: number[]): Promise<void> {
    for (const s of ['a', 'b'] as const) {
      for (const [k, kind] of KINDS.entries()) {
        const extra: string[] = [];
        for (let n = s === side ? counts[k] ?? 0 : 0; ; n += 1) {
          const key = pieceKey(slot, s, kind, n);
          if (await this.secure.get(key) === null) break;
          extra.push(key);
        }
        // From the end, so that a sweep cut short leaves no gap to stop the next one.
        for (const key of extra.reverse()) await this.secure.del(key);
      }
    }
  }

  /** Stores `computers` and nothing else: what is new or changed first, then what is gone. Throws when any of it
   * failed, and then nothing is erased: the old entry may be all there is of what could not be written. */
  async save(computers: Computer[]): Promise<void> {
    let failure: unknown = null;
    const each = async (work: () => Promise<void>) => { try { await work(); } catch (e) { failure ??= e; } };
    const kept = new Set(computers.map((c) => c.id));
    for (const c of computers) await each(() => this.write(c, kept));
    for (const [id, slot] of [...this.slots]) {
      if (failure === null && !kept.has(id)) await each(() => this.erase(id, slot));
    }
    if (failure !== null) throw failure;
  }

  /** The place for a new id. One that takes over from a computer at the same address, as when that has said who it
   * is, takes over its place: its lists go to the other side and the head changes last, so there is always one of the
   * two, also on a phone with no place left. */
  private slotFor(c: Computer, kept: Set<string>): number {
    for (const [id, slot] of this.slots) {
      const head = parsed(this.written.get(slot)?.head ?? null) as { conn?: unknown } | null;
      const conn = validConnection(head?.conn);
      if (!kept.has(id) && conn && sameSpot(conn, c.conn)) return slot;
    }
    const used = new Set([...this.slots.values(), ...this.shut]);
    for (let slot = 0; slot < MAX_COMPUTERS; slot += 1) if (!used.has(slot)) return slot;
    throw new Error('no room for another computer');
  }

  private async write(c: Computer, kept: Set<string>): Promise<void> {
    const slot = this.slots.get(c.id) ?? this.slotFor(c, kept);
    const was = this.written.get(slot);
    const pieces = piecesOf(c);
    const same = !!was?.pieces && KINDS.every((k) => was.pieces![k].join('\n') === pieces[k].join('\n'));
    const side: Side = !was ? 'a' : same ? was.side : was.side === 'a' ? 'b' : 'a';
    if (!same) {
      for (const kind of KINDS) {
        for (const [n, value] of pieces[kind].entries()) await this.secure.set(pieceKey(slot, side, kind, n), value);
      }
    }
    const counts = KINDS.map((k) => pieces[k].length);
    const head = JSON.stringify({ id: c.id, name: c.name, conn: validConnection(c.conn), seenAt: c.seenAt, side, pieces: counts });
    if (head !== was?.head) await this.secure.set(headKey(slot), head);
    for (const [id, at] of [...this.slots]) if (at === slot) this.slots.delete(id);
    this.slots.set(c.id, slot);
    this.written.set(slot, { head, side, pieces });
    if (!same) await this.sweep(slot, side, counts).catch(() => {});
  }

  /** The head goes last: until then the computer is still there to be removed again. */
  private async erase(id: string, slot: number): Promise<void> {
    const was = this.written.get(slot);
    if (was) this.written.set(slot, { ...was, pieces: null });
    await this.sweep(slot, 'a', [0, 0, 0]);
    await this.secure.del(headKey(slot));
    this.slots.delete(id);
    this.written.delete(slot);
  }
}

/** Everything the phone is paired with. The single repos stay where app 1.0.0 keeps them. */
export class StateStore {
  private computers = new ComputerStore({
    get: (k) => SecureStore.getItemAsync(k),
    set: (k, v) => SecureStore.setItemAsync(k, v),
    del: (k) => SecureStore.deleteItemAsync(k),
  });
  private singles: State['singles'] | null = null;

  async load(): Promise<State> {
    const [singles, computers] = await Promise.all([loadServers(), this.computers.load()]);
    this.singles = singles;
    return { singles, computers };
  }

  /** The computers go first: a single repo that moved into one may be listed twice for a moment, but is never lost. */
  async save(state: State): Promise<void> {
    await this.computers.save(state.computers);
    if (state.singles === this.singles) return;
    await saveServers(state.singles);
    this.singles = state.singles;
  }
}
