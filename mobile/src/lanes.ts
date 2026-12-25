/** How many repos of one computer are asked at a time in the background. Android sends five requests at once to one
 * computer and lets the rest wait, while their time limit runs: the ones left over are for what a person does. */
const LANES = 3;

/** Runs at most `n` at a time, the others in the order they came. */
export function lanes(n: number = LANES): <T>(run: () => Promise<T>) => Promise<T> {
  let free = n;
  const waiting: (() => void)[] = [];
  return async (run) => {
    if (free > 0) free -= 1;
    else await new Promise<void>((resolve) => { waiting.push(resolve); });
    try {
      return await run();
    } finally {
      const next = waiting.shift();
      if (next) next();
      else free += 1;
    }
  };
}

const hosts = new Map<string, ReturnType<typeof lanes>>();

/** The lanes to one computer, so that one that is away holds up no other. */
export function lanesTo(host: string): ReturnType<typeof lanes> {
  const key = host.toLowerCase();
  let to = hosts.get(key);
  if (!to) hosts.set(key, to = lanes());
  return to;
}
