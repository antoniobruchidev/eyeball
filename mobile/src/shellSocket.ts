// The terminal websocket and the attach/reattach policy around it.
// Pure: no React Native imports; the WebSocket constructor is injected.
import { encodeBase64 } from './base64';
import type { Down } from './shellBridge';

export type ShellEnd = 'locked' | 'evicted' | 'refused' | 'exited' | 'dropped';

/** Why a socket ended: a seen exit frame wins; 4002 the unlock ended, 1013 evicted for falling behind, 1008 refused. */
export function endFor(code: number, exitSeen: boolean): ShellEnd {
  if (exitSeen) return 'exited';
  if (code === 4002) return 'locked';
  if (code === 1013) return 'evicted';
  if (code === 1008) return 'refused';
  return 'dropped';
}

interface SocketLike {
  readyState: number;
  binaryType: string;
  send(data: string | ArrayBuffer): void;
  close(code?: number): void;
  onopen: (() => void) | null;
  onmessage: ((e: { data: unknown }) => void) | null;
  onclose: ((e: { code: number }) => void) | null;
  onerror: (() => void) | null;
}

/** React Native's WebSocket: the third argument carries the handshake headers on iOS and Android. */
export type WebSocketCtor = new (url: string, protocols: undefined, options: { headers: Record<string, string> }) => SocketLike;

export interface ShellEvents {
  onBytes(b64: string): void;
  /** `status` is the exit frame's status, null when none was seen. */
  onEnd(end: ShellEnd, status: number | null): void;
  onOpen?(): void;
  /** How large the terminal is; the computer tells it only to one who watches. */
  onSize?(cols: number, rows: number): void;
}

export interface ShellSocketOptions extends ShellEvents {
  url: string;
  headers: Record<string, string>;
  WebSocketImpl: WebSocketCtor;
}

const OPEN = 1;
const encoder = new TextEncoder();

export class ShellSocket {
  private ws: SocketLike | null = null;
  private closed = false;
  private exitStatus: number | null = null;
  private exitSeen = false;
  private size: { cols: number; rows: number } | null = null;

  constructor(private readonly opts: ShellSocketOptions) {}

  open(): void {
    if (this.closed || this.ws) return;
    const ws = new this.opts.WebSocketImpl(this.opts.url, undefined, { headers: this.opts.headers });
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => {
      if (this.closed) return;
      if (this.size) ws.send(resizeFrame(this.size.cols, this.size.rows));
      this.opts.onOpen?.();
    };
    ws.onmessage = (e) => {
      if (this.closed) return;
      if (typeof e.data === 'string') {
        this.control(e.data);
        return;
      }
      this.opts.onBytes(encodeBase64(new Uint8Array(e.data as ArrayBuffer)));
    };
    ws.onclose = (e) => {
      if (this.closed) return;
      this.closed = true;
      this.opts.onEnd(endFor(e.code, this.exitSeen), this.exitStatus);
    };
    ws.onerror = () => {}; // a close always follows
    this.ws = ws;
  }

  /** Keystrokes as a binary UTF-8 frame; dropped unless the socket is open. */
  send(text: string): void {
    const ws = this.ws;
    if (this.closed || !ws || ws.readyState !== OPEN) return;
    const bytes = encoder.encode(text);
    ws.send(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer);
  }

  /** Remembered, and sent now if open or else on open. */
  resize(cols: number, rows: number): void {
    this.size = { cols, rows };
    const ws = this.ws;
    if (!this.closed && ws && ws.readyState === OPEN) ws.send(resizeFrame(cols, rows));
  }

  /** Idempotent; a closed socket never calls back again. */
  close(): void {
    if (this.closed) return;
    this.closed = true;
    const ws = this.ws;
    if (!ws) return;
    ws.onopen = ws.onmessage = ws.onclose = null;
    ws.close();
  }

  private control(text: string): void {
    try {
      const frame = JSON.parse(text) as { exit?: { status?: unknown }; size?: { cols?: unknown; rows?: unknown } } | null;
      const { cols, rows } = frame?.size ?? {};
      if (typeof cols === 'number' && typeof rows === 'number') this.opts.onSize?.(cols, rows);
      const status = frame?.exit?.status;
      if (status === undefined) return;
      this.exitSeen = true;
      this.exitStatus = typeof status === 'number' ? status : null;
    } catch {
      // not a control frame we know
    }
  }
}

function resizeFrame(cols: number, rows: number): string {
  return JSON.stringify({ resize: { cols, rows } });
}

/** `locked`: needs an unlock; `reconnect`: evicted twice in a row; `dropped`/`refused`: offer a manual reconnect. */
export type LinkPhase = 'attaching' | 'open' | 'locked' | 'reconnect' | 'exited' | 'refused' | 'dropped';

export interface ShellLinkDeps {
  /** A ticket for the session, through the unlock gate; null when the unlock sheet was closed. */
  ticket(): Promise<string | null>;
  /** Builds (does not open) a socket for a ticket. */
  socket(ticket: string, events: ShellEvents): ShellSocket;
  /** Delivers a message to the terminal page. */
  view(msg: Down): void;
  onPhase(phase: LinkPhase): void;
  /** The unlock ended under an open socket (4002). Called once per such close. */
  onLocked(): void;
  onExited(status: number | null): void;
  now(): number;
}

const EVICTION_WINDOW_MS = 10_000;
/** How long after the app's return a drop is still that of its time in the background. */
const RETURN_WINDOW_MS = 10_000;
const REVIVABLE: LinkPhase[] = ['locked', 'reconnect', 'refused', 'dropped'];

/** One terminal view's attachment: at most one live socket, a fresh screen on every attach
 * (the server replays its buffer), and the reattach policy for each way a socket ends. */
export class ShellLink {
  private current: ShellSocket | null = null;
  private gen = 0;
  private disposed = false;
  private phase: LinkPhase | null = null;
  private lastEvictAt: number | null = null;
  private size: { cols: number; rows: number } | null = null;
  private unlock: string | undefined;
  private ownLoss = false;
  private returnedAt: number | null = null;
  private tokenGone = false;

  /** `unlock` is the host's unlock token when the link is made, so the first loss is seen as one. */
  constructor(private readonly deps: ShellLinkDeps, unlock?: string) {
    this.unlock = unlock;
  }

  /** Closes any current socket first (synchronously), then fetches a ticket and opens a new one. */
  attach(): void {
    if (this.disposed) return;
    this.current?.close();
    this.current = null;
    const gen = ++this.gen;
    this.setPhase('attaching');
    this.deps.view({ t: 'clear' });
    this.deps.ticket().then(
      (ticket) => {
        if (gen !== this.gen) return;
        if (ticket === null) {
          this.setPhase('locked');
          return;
        }
        const socket = this.deps.socket(ticket, {
          onOpen: () => { if (gen === this.gen) this.setPhase('open'); },
          onBytes: (b64) => { if (gen === this.gen) this.deps.view({ t: 'out', b64 }); },
          onEnd: (end, status) => { if (gen === this.gen) this.ended(end, status); },
        });
        this.current = socket;
        if (this.size) socket.resize(this.size.cols, this.size.rows);
        socket.open();
      },
      (e: unknown) => {
        if (gen !== this.gen || this.attachedOnReturn()) return;
        this.deps.view({ t: 'note', text: `[${e instanceof Error ? e.message : 'could not attach'}]` });
        this.setPhase('dropped');
      },
    );
  }

  /** Attaches again if the link is waiting on the user (locked, or a reconnect offered); otherwise nothing. */
  revive(): void {
    if (this.phase !== null && REVIVABLE.includes(this.phase)) this.attach();
  }

  /** The app is back. What was lost in the background is attached again without asking: a drop that is known, or one
   * that the phone tells only now. Once, so a computer that is away brings the Reconnect button. Not when the unlock
   * went meanwhile: that is asked for on a tap. `token`: as it is now, which may be news here. */
  appReturned(token: string | undefined): void {
    this.unlockChanged(token);
    if (this.tokenGone) return;
    if (this.phase === 'dropped') this.attach();
    else this.returnedAt = this.deps.now();
  }

  private attachedOnReturn(): boolean {
    const just = !this.tokenGone && this.returnedAt !== null && this.deps.now() - this.returnedAt < RETURN_WINDOW_MS;
    this.returnedAt = null;
    if (just) this.attach();
    return just;
  }

  /** The host's unlock token, as it is now. A token arriving revives a Locked link. A token going away (a background
   * cleared it, whether or not the server heard the lock) closes an open or attaching link and shows Locked, without
   * asking: the overlay asks on tap. Only a defined -> undefined change counts, so a host that never issues tokens is untouched. */
  unlockChanged(token: string | undefined): void {
    const lost = this.unlock !== undefined && token === undefined;
    this.unlock = token;
    if (lost) this.tokenGone = true;
    if (token !== undefined) {
      this.tokenGone = false;
      this.ownLoss = false;
      if (this.phase === 'locked') this.attach();
      return;
    }
    if (!lost) return;
    if (this.ownLoss) {
      this.ownLoss = false;
      return;
    }
    if (this.disposed || (this.phase !== 'open' && this.phase !== 'attaching')) return;
    this.current?.close();
    this.current = null;
    this.gen += 1;
    this.deps.view({ t: 'note', text: 'Locked' });
    this.setPhase('locked');
  }

  /** The next token loss is this link's own ticket gate dropping a token the server refused (it is already asking), not a lock. */
  expectOwnLoss(): void {
    this.ownLoss = true;
  }

  send(text: string): void {
    this.current?.send(text);
  }

  resize(cols: number, rows: number): void {
    this.size = { cols, rows };
    this.current?.resize(cols, rows);
  }

  dispose(): void {
    this.disposed = true;
    this.gen += 1;
    this.current?.close();
    this.current = null;
  }

  private ended(end: ShellEnd, status: number | null): void {
    this.current = null;
    switch (end) {
      case 'locked':
        this.deps.view({ t: 'note', text: 'Locked' });
        this.setPhase('locked');
        this.deps.onLocked();
        return;
      case 'evicted': {
        const now = this.deps.now();
        const again = this.lastEvictAt !== null && now - this.lastEvictAt < EVICTION_WINDOW_MS;
        this.lastEvictAt = now;
        if (!again) {
          this.attach();
          return;
        }
        this.deps.view({ t: 'note', text: '[fell behind twice; tap Reconnect]' });
        this.setPhase('reconnect');
        return;
      }
      case 'exited':
        this.deps.view({ t: 'note', text: `[session exited with status ${status ?? '?'}]` });
        this.setPhase('exited');
        this.deps.onExited(status);
        return;
      case 'refused':
        this.deps.view({ t: 'note', text: '[the computer refused the connection]' });
        this.setPhase('refused');
        return;
      case 'dropped':
        if (this.attachedOnReturn()) return;
        this.deps.view({ t: 'note', text: '[disconnected]' });
        this.setPhase('dropped');
        return;
    }
  }

  private setPhase(phase: LinkPhase): void {
    this.phase = phase;
    this.deps.onPhase(phase);
  }
}
