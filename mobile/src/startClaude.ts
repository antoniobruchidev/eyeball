import type { AgentSession } from './api';
import { claudeButton } from './claudeButton';

export interface StartSteps {
  list(): Promise<AgentSession[]>;
  /** A new terminal; null when the unlock was closed. */
  open(): Promise<AgentSession | null>;
  /** Types the command into a terminal if `may` still says so just before; null when the unlock was closed, else what `may` said. */
  type(session: string, may: () => Promise<boolean>): Promise<boolean | null>;
}

/** The terminal where Claude can be started: `wanted` if it is free, else another free one; null if none is. */
export function whereToStart(sessions: AgentSession[], wanted?: string): string | null {
  const free = sessions.filter((s) => claudeButton(s).kind === 'start');
  return (free.find((s) => s.id === wanted) ?? free[0])?.id ?? null;
}

/** Starts Claude as the terminal's own button does, and gives the terminal it is in; null when the unlock was closed. */
export async function startClaude(steps: StartSteps, wanted?: string): Promise<string | null> {
  const now = await steps.list();
  // Started by someone else in the meantime. Where one terminal is meant, only what runs there counts.
  const running = now.find((s) => claudeButton(s).kind === 'mic' && (wanted === undefined || s.id === wanted));
  if (running) return running.id;
  const id = whereToStart(now, wanted) ?? (await steps.open())?.id;
  if (id === undefined) return null;
  const typed = await steps.type(id, async () => (await steps.list()).some((s) => s.id === id && claudeButton(s).kind === 'start'));
  if (typed === false) throw new Error('Something else was started in that terminal meanwhile. Nothing was done.');
  return typed === null ? null : id;
}

/** The terminals where this phone just started Claude: the computer sees it there only some seconds later. */
const started = new Map<string, number>();
const STARTS_WITHIN_MS = 20_000;
export function markStarted(session: string): void { started.set(session, Date.now()); }
export function startsNow(session: string): boolean { return Date.now() - (started.get(session) ?? -Infinity) < STARTS_WITHIN_MS; }
