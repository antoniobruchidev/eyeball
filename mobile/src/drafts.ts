import { useCallback, useSyncExternalStore } from 'react';
import { describeError } from './api';

/** What was typed and not sent yet, by repo (its `serverKey`) and field. It outlives the page, which goes whenever the
 * repo stops for a moment, but not the app: nothing of it is stored. */
const kept = new Map<string, Map<string, unknown>>();
const listeners = new Set<() => void>();
const changed = () => { for (const f of [...listeners]) f(); };
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };

/** An object counts as empty only if it is `empty` itself. */
type Plain = string | boolean | object;

export function readDraft<T extends Plain>(repo: string, field: string, empty: T): T {
  return (kept.get(repo)?.get(field) as T | undefined) ?? empty;
}

export function writeDraft<T extends Plain>(repo: string, field: string, value: T, empty: T): void {
  if (value === empty) kept.get(repo)?.delete(field);
  else kept.set(repo, (kept.get(repo) ?? new Map<string, unknown>()).set(field, value));
  changed();
}

/** For a repo that left the phone. */
export function forgetDrafts(repo: string): void {
  sends.delete(repo);
  kept.delete(repo);
  changed();
}

interface Round { id: number; note?: string | null }

/** The note a person writes for one round of a check. Each verdict and each reopening changes the check's own note,
 * which tells the rounds apart. */
export const checkField = ({ id, note }: Round): string => `check ${id} ${note ?? ''}`;

/** Drops the notes of rounds that are over, now that the repo's list was read. */
export function keepChecks(repo: string, tasks: Round[]): void {
  const open = new Set(tasks.map(checkField));
  let any = false;
  for (const of of [kept.get(repo), sends.get(repo)]) {
    for (const field of [...(of?.keys() ?? [])]) if (field.startsWith('check ') && !open.has(field)) any = of!.delete(field) || any;
  }
  if (any) changed();
}

/** `error`: why the last try failed. */
export interface Sending { busy: boolean; error: string | null }
const IDLE: Sending = { busy: false, error: null };
const sends = new Map<string, Map<string, Sending>>();

/** How the sending of a draft goes, whichever page began it. */
export function useSending(repo: string, field: string): Sending {
  return useSyncExternalStore(subscribe, () => sends.get(repo)?.get(field) ?? IDLE);
}

/** Runs `work` unless this draft is on its way already. True once it was sent. */
export async function sendOnce(repo: string, field: string, work: () => Promise<void>): Promise<boolean> {
  const of = sends.get(repo) ?? new Map<string, Sending>();
  if (of.get(field)?.busy) return false;
  const mine: Sending = { busy: true, error: null };
  const end = (error: string | null) => {
    // The repo or the round may be gone, and another send in its place.
    if (sends.get(repo)?.get(field) !== mine) return;
    if (error === null) of.delete(field); else of.set(field, { busy: false, error });
    changed();
  };
  sends.set(repo, of.set(field, mine));
  changed();
  try {
    await work();
    end(null);
    return true;
  } catch (e) {
    end(describeError(e));
    return false;
  }
}

/** Like useState, for a field of a page of a repo. */
export function useDraft(repo: string, field: string, empty: string): [string, (value: string) => void];
export function useDraft(repo: string, field: string, empty: boolean): [boolean, (value: boolean) => void];
export function useDraft<T extends object>(repo: string, field: string, empty: T): [T, (value: T) => void];
export function useDraft<T extends Plain>(repo: string, field: string, empty: T): [T, (value: T) => void] {
  const value = useSyncExternalStore(subscribe, () => readDraft(repo, field, empty));
  return [value, useCallback((next: T) => writeDraft(repo, field, next, empty), [repo, field, empty])];
}
