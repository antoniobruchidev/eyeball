import { describeError, isApiError, type AgentSession } from './api';
import { claudeButton } from './claudeButton';

export interface StartSteps {
  list(): Promise<AgentSession[]>;
  /** A new terminal; null when the unlock was closed. */
  open(): Promise<AgentSession | null>;
  /** Types the command into a terminal if `may` still says so just before; null when the unlock was closed, else what
   * `may` said. `picked`: others may be looking at it. */
  type(session: string, may: () => Promise<boolean>, picked: boolean): Promise<boolean | null>;
}

const TAKEN = 'Something else was started in that terminal meanwhile. Nothing was done.';

/** The terminal that this phone opened for Claude in a repo, while Claude could not be started in it. */
const opened = new Map<string, string>();

/** Starts Claude and gives the terminal it is in; null when the unlock was closed. That is a new terminal unless the
 * person picked one: in another that waits at its prompt somebody may have begun a line, which nobody can see here.
 * One that was opened for this and got no Claude is used at the next try, or each try would leave another behind. */
export async function startClaude(repo: string, steps: StartSteps, picked?: string): Promise<string | null> {
  const free = (list: AgentSession[], id: string) => list.some((s) => s.id === id && claudeButton(s).kind === 'start');
  const now = await steps.list();
  // Started by someone else in the meantime. Where one terminal is meant, only what runs there counts.
  const running = now.find((s) => claudeButton(s).kind === 'mic' && (picked === undefined || s.id === picked));
  if (running) return running.id;
  if (picked !== undefined) {
    if (!free(now, picked)) throw new Error(TAKEN);
    const typed = await steps.type(picked, async () => free(await steps.list(), picked), true);
    if (typed === false) throw new Error(TAKEN);
    return typed === null ? null : picked;
  }
  const last = opened.get(repo);
  const unused = last !== undefined && free(now, last) && !now.find((s) => s.id === last)?.clients;
  const id = unused ? last : (await steps.open())?.id;
  if (id === undefined) return null;
  opened.set(repo, id);
  let typed: boolean | null;
  try {
    typed = await steps.type(id, async () => free(await steps.list(), id), false);
  } catch (e) {
    const why = isApiError(e) || !(e instanceof Error) ? describeError(e) : e.message;
    throw new Error(`${why.replace(/([^.!?])$/, '$1.')} A new terminal was opened for Claude; Start Claude goes on in that one.`);
  }
  if (typed === null) return null;
  opened.delete(repo);
  if (!typed) throw new Error('Something else was started in the new terminal meanwhile, so Claude was not.');
  return id;
}

/** The terminals where this phone just started Claude: the computer sees it there only some seconds later. */
const started = new Map<string, number>();
const STARTS_WITHIN_MS = 20_000;
export function markStarted(session: string): void { started.set(session, Date.now()); }
export function startsNow(session: string): boolean { return Date.now() - (started.get(session) ?? -Infinity) < STARTS_WITHIN_MS; }
