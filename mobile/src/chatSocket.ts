// The websocket of a chat and the reconnect policy around it.
// Pure: no React Native imports; the ticket, the socket and the timer are injected.
import type { ChatFrame } from './agentChatApi';
import { isApiError } from './api';

/** `away`: not connected for now; `locked`: needs an unlock; `gone`: the computer has no such chat any more. */
export type ChatPhase = 'connecting' | 'live' | 'away' | 'locked' | 'gone';

export interface SocketEvents {
  onMessage(data: unknown): void;
  onClose(code: number): void;
}

export interface ChatLinkDeps {
  ticket(): Promise<string>;
  /** Opens a socket for a ticket. */
  socket(ticket: string, events: SocketEvents): { close(): void };
  /** Runs `run` after `ms`; gives the function that cancels it. */
  later(ms: number, run: () => void): () => void;
  onFrame(frame: ChatFrame): void;
  onPhase(phase: ChatPhase): void;
}

const RETRY_MS = [1000, 2000, 5000];
/** The close of a socket whose unlock ended. */
export const LOCKED_CLOSE_CODE = 4002;

/** One chat's connection: at most one socket, and back after each loss but that of the unlock or of the chat. */
export class ChatLink {
  private current: { close(): void } | null = null;
  private cancel: (() => void) | null = null;
  /** Bumped to leave an attempt: its ticket, socket and timer are not heard any more. */
  private gen = 0;
  private tries = 0;
  private paused = false;
  private disposed = false;
  private phase: ChatPhase = 'connecting';

  /** `unlock` is the phone's unlock token when the link is made, so the first loss is seen as one. */
  constructor(private readonly deps: ChatLinkDeps, private unlock?: string) {}

  /** Connects now, whatever was going on. */
  start(): void {
    if (this.disposed) return;
    this.paused = false;
    this.begin();
  }

  /** Closes, and stays closed until `resume`. */
  pause(): void {
    if (this.disposed) return;
    this.paused = true;
    this.drop();
    if (this.phase !== 'locked' && this.phase !== 'gone') this.setPhase('away');
  }

  resume(): void {
    if (this.disposed || !this.paused) return;
    this.paused = false;
    if (this.phase !== 'locked' && this.phase !== 'gone') this.begin();
  }

  /** The phone's unlock token, as it is now. One that goes closes the link; one that arrives opens a locked link.
   * A server without a terminal password never gives one, and nothing happens here. */
  unlockChanged(token: string | undefined): void {
    const lost = this.unlock !== undefined && token === undefined;
    this.unlock = token;
    if (this.disposed) return;
    if (lost) {
      this.drop();
      this.setPhase('locked');
    } else if (token !== undefined && this.phase === 'locked') {
      if (this.paused) this.setPhase('away');
      else this.begin();
    }
  }

  dispose(): void {
    this.disposed = true;
    this.drop();
  }

  private begin(): void {
    this.drop();
    this.tries = 0;
    this.setPhase('connecting');
    this.connect();
  }

  private drop(): void {
    this.gen += 1;
    this.cancel?.();
    this.cancel = null;
    this.current?.close();
    this.current = null;
  }

  private connect(): void {
    const gen = ++this.gen;
    const used = this.unlock;
    this.deps.ticket().then(
      (ticket) => {
        if (gen !== this.gen) return;
        try {
          this.current = this.deps.socket(ticket, {
            onMessage: (data) => { if (gen === this.gen) this.received(data); },
            onClose: (code) => {
              if (gen !== this.gen) return;
              this.current = null;
              if (code === LOCKED_CLOSE_CODE) this.refused(used);
              else this.lost();
            },
          });
        } catch {
          this.lost();
        }
      },
      (e: unknown) => {
        if (gen !== this.gen) return;
        if (isApiError(e, 'gone')) this.setPhase('gone');
        else if (isApiError(e, 'locked')) this.refused(used);
        else this.lost();
      },
    );
  }

  private received(data: unknown): void {
    const frame = frameOf(data);
    if (!frame) return;
    this.deps.onFrame(frame);
    if (frame.f !== 'snapshot') return;
    this.tries = 0;
    this.setPhase('live');
  }

  /** The computer does not take the unlock `used`. */
  private refused(used: string | undefined): void {
    // A fresh unlock landed meanwhile: use it rather than asking for one.
    if (this.unlock !== undefined && this.unlock !== used) this.begin();
    else {
      this.gen += 1;
      this.setPhase('locked');
    }
  }

  private lost(): void {
    this.gen += 1;
    this.setPhase('away');
    const ms = RETRY_MS[Math.min(this.tries, RETRY_MS.length - 1)];
    this.tries += 1;
    this.cancel = this.deps.later(ms, () => this.connect());
  }

  private setPhase(phase: ChatPhase): void {
    this.phase = phase;
    this.deps.onPhase(phase);
  }
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** Whether the view can hold it. A newer server may have other kinds. */
const isItem = (item: unknown): boolean =>
  isObject(item) && typeof item.id === 'string' && typeof item.t === 'string' && (item.t !== 'question' || isObject(item.question));

/** The frame in a message, or null for what is not one that is known here. */
function frameOf(data: unknown): ChatFrame | null {
  if (typeof data !== 'string') return null;
  let frame: unknown;
  try {
    frame = JSON.parse(data);
  } catch {
    return null;
  }
  if (!isObject(frame)) return null;
  const whole = frame.f === 'snapshot' ? isObject(frame.state) && Array.isArray(frame.items) && frame.items.every(isItem)
    : frame.f === 'state' ? isObject(frame.state)
      : frame.f === 'item' ? isItem(frame.item)
        : frame.f === 'piece' && typeof frame.id === 'string' && typeof frame.text === 'string';
  return whole ? (frame as unknown as ChatFrame) : null;
}
