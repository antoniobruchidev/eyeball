import { encodeBase64 } from './base64';

/** A Claude repaint can be large, but an unread backlog past this means the
 * view has fallen behind; resyncing from the server's replay beats growing. */
export const MAX_PENDING_BYTES = 1 << 20;

export interface PullResult {
  /** New output since the last pull, base64. */
  data: string;
  /** The PTY size, only when it changed since the last pull. */
  size: { cols: number; rows: number } | null;
  /** Clear the screen before writing: this is a fresh replay. */
  reset: boolean;
  ended: boolean;
}

/** What the native socket hands the DOM view. The view pulls instead of
 * receiving props, because props are serialized per render and chunks that
 * arrive between two renders would be lost. */
export class TerminalStream {
  private chunks: Uint8Array[] = [];
  private pending = 0;
  private size: { cols: number; rows: number } | null = null;
  private sizeChanged = false;
  private resetPending = false;
  // The server queues the replay before the size frame, so after a restart
  // the data is held until the size has arrived and the view can be sized
  // before the replay is written into it.
  private awaitingSize = false;
  private onReply: ((id: string) => void) | null = null;
  overflowed = false;
  ended = false;
  /** When output last arrived; whether Claude is still working. */
  lastOutputAt: number | null = null;

  constructor(private now: () => number = Date.now) {}

  pushBytes(buf: ArrayBuffer): void {
    this.lastOutputAt = this.now();
    if (this.overflowed) return;
    const chunk = new Uint8Array(buf);
    if (this.pending + chunk.length > MAX_PENDING_BYTES) {
      this.chunks = [];
      this.pending = 0;
      this.overflowed = true;
      return;
    }
    this.chunks.push(chunk);
    this.pending += chunk.length;
  }

  setReplyListener(fn: ((id: string) => void) | null): void {
    this.onReply = fn;
  }

  pushText(text: string): void {
    let frame: unknown;
    try {
      frame = JSON.parse(text);
    } catch {
      return;
    }
    const notice = (frame as { reply?: { id?: unknown } })?.reply;
    if (notice && typeof notice.id === 'string') {
      this.onReply?.(notice.id);
      return;
    }
    const f = frame as { size?: { cols?: unknown; rows?: unknown }; exit?: unknown };
    if (f?.size && typeof f.size.cols === 'number' && typeof f.size.rows === 'number') {
      this.size = { cols: f.size.cols, rows: f.size.rows };
      this.sizeChanged = true;
      this.awaitingSize = false;
    } else if (f?.exit) {
      this.ended = true;
    }
  }

  take(): PullResult {
    if (this.awaitingSize && !this.ended) {
      return { data: '', size: null, reset: false, ended: false };
    }
    const all = new Uint8Array(this.pending);
    let at = 0;
    for (const c of this.chunks) {
      all.set(c, at);
      at += c.length;
    }
    this.chunks = [];
    this.pending = 0;
    const result: PullResult = {
      data: encodeBase64(all),
      size: this.sizeChanged ? this.size : null,
      reset: this.resetPending,
      ended: this.ended,
    };
    this.sizeChanged = false;
    this.resetPending = false;
    return result;
  }

  /** A new socket is attaching: drop the old backlog; the replay that
   * follows repaints the screen from scratch. */
  restart(): void {
    this.chunks = [];
    this.pending = 0;
    this.overflowed = false;
    this.resetPending = true;
    this.sizeChanged = false;
    this.awaitingSize = true;
  }
}

/** What to do when the socket closes. 1008 is the server refusing (a spent
 * ticket, no permission): retrying would only loop. */
export function afterClose(code: number, ended: boolean): 'reconnect' | 'stop' | 'refused' {
  if (ended) return 'stop';
  if (code === 1008) return 'refused';
  return 'reconnect';
}
