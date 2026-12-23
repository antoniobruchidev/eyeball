import type { ShellEvents, ShellSocket } from './shellSocket';

/** A shell that prints its greeting or prompt would swallow or garble what is typed into it. */
const QUIET_MS = 300;
const AT_MOST_MS = 3000;
const OPENS_WITHIN_MS = 10_000;
const SIZE_WITHIN_MS = 4000;

type Make<K extends keyof ShellSocket> = (events: ShellEvents) => Pick<ShellSocket, K>;

/** How large a terminal is, asked by a `make` that only watches it; null if it does not say. */
export function sizeOf(make: Make<'open' | 'close'>): Promise<{ cols: number; rows: number } | null> {
  return new Promise((resolve) => {
    const end = (size: { cols: number; rows: number } | null) => { clearTimeout(timer); socket.close(); resolve(size); };
    const socket = make({ onBytes: () => {}, onSize: (cols, rows) => end({ cols, rows }), onEnd: () => end(null) });
    const timer = setTimeout(() => end(null), SIZE_WITHIN_MS);
    socket.open();
  });
}

/** Types `text` into a terminal nobody looks at, once it has fallen silent and `may` agrees. True if it was typed. */
export function typeOnce(make: Make<'open' | 'send' | 'close'>, text: string, may: () => Promise<boolean>): Promise<boolean> {
  return new Promise((resolve, reject) => {
    let over = false;
    let quiet: ReturnType<typeof setTimeout> | undefined;
    let last: ReturnType<typeof setTimeout> | undefined;
    const end = (settle: () => void) => {
      if (over) return;
      over = true;
      clearTimeout(quiet);
      clearTimeout(last);
      socket.close();
      settle();
    };
    let asked = false;
    let typed = false;
    const lost = () => end(() => reject(new Error(typed ? 'It is not known whether Claude starts. Look in the terminal.' : 'The terminal could not be reached. Nothing was typed into it.')));
    const go = () => {
      if (asked || over) return;
      asked = true;
      may().then((yes) => {
        if (over) return;
        if (yes) { typed = true; socket.send(text); }
        // Closed a moment later, so that it is on its way.
        last = setTimeout(() => end(() => resolve(yes)), yes ? QUIET_MS : 0);
      }, lost);
    };
    const soon = () => { clearTimeout(quiet); quiet = setTimeout(go, QUIET_MS); };
    const socket = make({
      onOpen: () => { clearTimeout(last); last = setTimeout(go, AT_MOST_MS); soon(); },
      onBytes: () => { if (!asked) soon(); },
      onEnd: lost,
    });
    last = setTimeout(lost, OPENS_WITHIN_MS);
    socket.open();
  });
}
