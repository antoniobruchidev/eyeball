import { useCallback, useSyncExternalStore } from 'react';

/** What was typed and not sent yet, by repo (its `serverKey`) and field. It outlives the page, which goes whenever the
 * repo stops for a moment, but not the app: nothing of it is stored. */
const kept = new Map<string, Map<string, unknown>>();
const listeners = new Set<() => void>();
const changed = () => { for (const f of [...listeners]) f(); };
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };

type Plain = string | boolean;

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
  if (kept.delete(repo)) changed();
}

/** Like useState, for a field of a page of a repo. */
export function useDraft(repo: string, field: string, empty: string): [string, (value: string) => void];
export function useDraft(repo: string, field: string, empty: boolean): [boolean, (value: boolean) => void];
export function useDraft<T extends Plain>(repo: string, field: string, empty: T): [T, (value: T) => void] {
  const value = useSyncExternalStore(subscribe, () => readDraft(repo, field, empty));
  return [value, useCallback((next: T) => writeDraft(repo, field, next, empty), [repo, field, empty])];
}
