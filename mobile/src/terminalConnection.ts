import { afterClose, type TerminalStream } from './terminalStream';

export type TerminalStatus = 'connecting' | 'live' | 'ended' | 'error';

export interface SocketLike {
  binaryType: string;
  onopen: (() => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number }) => void) | null;
  close(): void;
}

export interface TerminalConnectionDeps {
  stream: TerminalStream;
  fetchTicket: () => Promise<string>;
  createSocket: (ticket: string) => SocketLike;
  onStatus: (status: TerminalStatus, error: string | null) => void;
}

export const RECONNECT_MS = 1000;
export const OVERFLOW_CHECK_MS = 250;

/** The socket lifecycle, free of React so it can be tested. Invariants: at
 * most one socket or connection attempt at a time; nothing reopens after the
 * session ended or the server refused; handlers of a replaced socket are inert. */
export class TerminalConnection {
  private socket: SocketLike | null = null;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private attempting = false; // a ticket fetch is in flight
  private finished = false; // ended or refused: never reopen
  private stopped = false;
  private watch: ReturnType<typeof setInterval> | null = null;

  constructor(private deps: TerminalConnectionDeps) {}

  start(): void {
    this.watch = setInterval(() => this.checkOverflow(), OVERFLOW_CHECK_MS);
    void this.open();
  }

  stop(): void {
    this.stopped = true;
    if (this.watch) clearInterval(this.watch);
    this.watch = null;
    this.clearRetry();
    const s = this.socket;
    this.socket = null;
    s?.close();
  }

  private clearRetry(): void {
    if (this.retry) clearTimeout(this.retry);
    this.retry = null;
  }

  private schedule(ms: number): void {
    this.clearRetry();
    this.retry = setTimeout(() => {
      this.retry = null;
      void this.open();
    }, ms);
  }

  // A view that fell too far behind resyncs from the server's replay.
  private checkOverflow(): void {
    const { stream } = this.deps;
    if (this.stopped || this.finished || stream.ended || this.attempting) return;
    if (!stream.overflowed || !this.socket) return;
    const old = this.socket;
    this.socket = null;
    old.close();
    void this.open();
  }

  private async open(): Promise<void> {
    if (this.stopped || this.finished || this.attempting || this.socket) return;
    this.clearRetry();
    this.attempting = true;
    this.deps.onStatus('connecting', null);
    let ticket: string;
    try {
      ticket = await this.deps.fetchTicket();
    } catch (e) {
      this.attempting = false;
      if (this.stopped) return;
      this.deps.onStatus('error', e instanceof Error ? e.message : 'could not reach the terminal');
      this.schedule(RECONNECT_MS * 3);
      return;
    }
    this.attempting = false;
    if (this.stopped) return;
    this.deps.stream.restart();
    const ws = this.deps.createSocket(ticket);
    ws.binaryType = 'arraybuffer';
    this.socket = ws;
    ws.onopen = () => {
      if (this.socket === ws) this.deps.onStatus('live', null);
    };
    ws.onmessage = (event) => {
      if (this.socket !== ws) return;
      if (typeof event.data === 'string') this.deps.stream.pushText(event.data);
      else this.deps.stream.pushBytes(event.data as ArrayBuffer);
    };
    ws.onclose = (event) => {
      if (this.socket !== ws) return;
      this.socket = null;
      const next = afterClose(event.code, this.deps.stream.ended);
      if (next === 'stop') {
        this.finished = true;
        this.deps.onStatus('ended', null);
      } else if (next === 'refused') {
        this.finished = true;
        this.deps.onStatus('error', 'the server refused the terminal connection');
      } else {
        this.schedule(RECONNECT_MS);
      }
    };
  }
}
