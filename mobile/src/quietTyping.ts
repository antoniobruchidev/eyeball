import type { ShellEvents, ShellSocket } from './shellSocket';

/** A shell that prints its greeting or prompt would swallow or garble what is typed into it. */
const QUIET_MS = 300;
const AT_MOST_MS = 3000;
const OPENS_WITHIN_MS = 10_000;

/** Types `text` into a terminal nobody looks at, once it has fallen silent and `may` agrees. True if it was typed. */
export function typeOnce(make: (events: ShellEvents) => Pick<ShellSocket, 'open' | 'send' | 'close'>, text: string, may: () => Promise<boolean>): Promise<boolean> {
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
    const lost = () => end(() => reject(new Error('The terminal could not be reached. Nothing was done.')));
    let asked = false;
    const go = () => {
      if (asked || over) return;
      asked = true;
      may().then((yes) => {
        if (over) return;
        if (yes) socket.send(text);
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
