import { useSyncExternalStore } from 'react';
import { describeError, isApiError } from './api';
import { TERMINAL_ONLY, TOO_LONG, type Given } from './ask';

/** The answers given on this phone, by repo and question: the same question can have a card on two pages, and a card
 * goes and comes with its page. In memory only, without what was answered. */
const answers = new Map<string, Given>();
const listeners = new Set<() => void>();
const idOf = (repo: string, question: string) => `${repo} ${question}`;

export const givenTo = (repo: string, question: string): Given | undefined => answers.get(idOf(repo, question));

export function useGiven(repo: string, question: string): Given | undefined {
  return useSyncExternalStore((f) => { listeners.add(f); return () => { listeners.delete(f); }; }, () => givenTo(repo, question));
}

const WORDS: Record<string, string> = { already_answered: 'Already answered.', terminal_only: TERMINAL_ONLY, cut: TOO_LONG };

function failed(e: unknown, words: Record<string, string>): Given {
  const at = Date.now();
  // Whether it was lost on the way there or on the way back is not to be told.
  if (isApiError(e, 'unreachable')) return { kind: 'unknown', at };
  if (isApiError(e, 'locked') && e.lockReason === 'locked') {
    return { kind: 'refused', at, reason: 'locked', text: words.locked ?? 'The terminal was locked again, so nothing was answered.' };
  }
  const reason = isApiError(e) ? e.reason ?? e.lockReason ?? null : null;
  return { kind: 'refused', at, reason, text: (reason && words[reason]) || `Not answered: ${describeError(e)}` };
}

/** A refusal that is old news is said no more. One that says that the question is over stays. */
export function forgetRefusal(repo: string, question: string): void {
  const given = givenTo(repo, question);
  if (given?.kind !== 'refused' || given.reason === 'already_answered') return;
  answers.delete(idOf(repo, question));
  for (const f of [...listeners]) f();
}

/** Gives one answer to one question, and never by itself a second time. Null if one is on its way or was taken.
 * `words`: what is said of a refusal, by its reason. */
export async function give(repo: string, question: string, send: () => Promise<void>, words: Record<string, string> = WORDS): Promise<Given | null> {
  const id = idOf(repo, question);
  const before = answers.get(id)?.kind;
  if (before === 'sending' || before === 'answered') return null;
  const put = (g: Given) => { answers.set(id, g); for (const f of [...listeners]) f(); return g; };
  put({ kind: 'sending' });
  try {
    await send();
    return put({ kind: 'answered', at: Date.now() });
  } catch (e) {
    return put(failed(e, words));
  }
}
