import type { AgentSession } from './api';
import { claudeButton } from './claudeButton';

export interface StartSteps {
  list(): Promise<AgentSession[]>;
  /** A new terminal; null when the unlock was closed. */
  open(): Promise<AgentSession | null>;
  /** Types the command into a terminal if `may` still says so just before; null when the unlock was closed, else what
   * `may` said. `picked`: others may be looking at it. */
  type(session: string, may: () => Promise<boolean>, picked: boolean): Promise<boolean | null>;
}

/** Starts Claude and gives the terminal it is in; null when the unlock was closed. That is a new terminal unless the
 * person picked one: in another that waits at its prompt somebody may have begun a line, which nobody can see here. */
export async function startClaude(steps: StartSteps, picked?: string): Promise<string | null> {
  const free = (list: AgentSession[], id: string) => list.some((s) => s.id === id && claudeButton(s).kind === 'start');
  const taken = () => new Error('Something else was started in that terminal meanwhile. Nothing was done.');
  const now = await steps.list();
  // Started by someone else in the meantime. Where one terminal is meant, only what runs there counts.
  const running = now.find((s) => claudeButton(s).kind === 'mic' && (picked === undefined || s.id === picked));
  if (running) return running.id;
  if (picked !== undefined && !free(now, picked)) throw taken();
  const id = picked ?? (await steps.open())?.id;
  if (id === undefined) return null;
  const typed = await steps.type(id, async () => free(await steps.list(), id), picked !== undefined);
  if (typed === false) throw taken();
  return typed === null ? null : id;
}

/** The terminals where this phone just started Claude: the computer sees it there only some seconds later. */
const started = new Map<string, number>();
const STARTS_WITHIN_MS = 20_000;
export function markStarted(session: string): void { started.set(session, Date.now()); }
export function startsNow(session: string): boolean { return Date.now() - (started.get(session) ?? -Infinity) < STARTS_WITHIN_MS; }
