import { describeError, isApiError } from './api';
import type { Question } from './askPerson';
import type { ComputerView, RepoState } from './computers';
import type { Stopped } from './managerApi';

export type PowerAction = 'start' | 'stop' | 'restart';

const BY_STATE: Partial<Record<RepoState, PowerAction[]>> = { running: ['restart', 'stop'], stopped: ['start'], failed: ['start'] };

/** What can be done from here with a repo of a computer, or why nothing can. */
export function powerFor(state: RepoState, computer: Pick<ComputerView, 'name' | 'status' | 'terminalLock'>): { actions: PowerAction[]; why: string | null } {
  if (state === 'running_elsewhere') {
    return { actions: [], why: 'It was started outside the repo manager, so it can only be stopped where it was started.' };
  }
  const actions = BY_STATE[state] ?? [];
  if (actions.length === 0) return { actions, why: null };
  if (computer.status !== 'ok') {
    return { actions: [], why: `${computer.name} does not answer, so this repo cannot be ${state === 'running' ? 'stopped or restarted' : 'started'} now.` };
  }
  if (computer.terminalLock === 'no_password') {
    return { actions: [], why: `To start and stop repos from here, set a terminal password: run eyeball terminal-password on ${computer.name}.` };
  }
  return { actions, why: null };
}

export const TITLE: Record<PowerAction, string> = { start: 'Start', stop: 'Stop', restart: 'Restart' };
export const UNDER_WAY: Record<PowerAction, string> = { start: 'Starting…', stop: 'Stopping…', restart: 'Restarting…' };

/** What stopping ends. `sessions` null: the repo could not tell. */
export function endsText(action: 'stop' | 'restart', name: string, sessions: number | null): Question {
  const body = sessions === null ? 'It is not known whether terminals are open there. Any that are open end, and Claude if it runs in them.'
    : sessions === 0 ? `No terminal is open. ${action === 'stop' ? 'Testers can’t reach it until you start it again.' : 'It is back in a moment.'}`
    : sessions === 1 ? 'Its open terminal ends, and Claude if it runs there.'
      : `Its ${sessions} open terminals end, and Claude if it runs there.`;
  return { title: `${TITLE[action]} ${name}?`, body, button: TITLE[action] };
}

const STAYS = 'and it no longer buzzes here. Nothing changes on the computer.';

export function removeComputerText(name: string, repos: number): Question {
  const who = repos === 0 ? 'It leaves' : `It and its ${repos} ${repos === 1 ? 'repo' : 'repos'} leave`;
  return { title: `Remove ${name}?`, body: `${who} this phone, ${STAYS} To get it back, scan its code again.`, button: 'Remove' };
}

export function removeRepoText(name: string): Question {
  return { title: `Remove ${name}?`, body: `It leaves this phone, ${STAYS} To get it back, connect to it again.`, button: 'Remove' };
}

/** Why it did not work. Stopping can take longer than the phone waits, which is no failure. */
export function failureText(e: unknown): string {
  return isApiError(e, 'unreachable') && e.timedOut ? 'The computer has not answered yet. Once it does, its state is shown here.' : describeError(e);
}

/** The terminal password was needed after the person had left, where it is not asked for. */
export const leftText = (action: PowerAction) => `Nothing was done: the terminal password was still needed. Press ${TITLE[action]} again.`;

/** The last lines of a log, or null when it has none. */
export function logEnd(log: string[], lines: number): string | null {
  let end = log.length;
  while (end > 0 && log[end - 1].trim() === '') end -= 1;
  return end === 0 ? null : log.slice(Math.max(0, end - lines), end).join('\n');
}

/** Starting, stopping and restarting give null when the unlock sheet was closed. */
export interface PowerSteps {
  start(): Promise<unknown>;
  stop(confirm: boolean): Promise<Stopped | null>;
  restart(confirm: boolean): Promise<Stopped | null>;
  /** How many terminals are open now; null when nobody knows. */
  count(): Promise<number | null>;
  /** Shows what ends, and settles with the answer. */
  ask(sessions: number | null): Promise<boolean>;
}

/** Starts, or asks and then stops or restarts. If none was said to be open, the computer checks that once more, and
 * the person is asked again about one opened since. */
export async function runPower(action: PowerAction, steps: PowerSteps): Promise<void> {
  if (action === 'start') { await steps.start(); return; }
  const open = await steps.count();
  if (!await steps.ask(open)) return;
  const first = await steps[action](open !== 0);
  if (first && !first.done && (first.sessions === null || await steps.ask(first.sessions))) await steps[action](true);
}
