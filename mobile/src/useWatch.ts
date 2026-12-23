import { useFocusEffect } from 'expo-router';
import { useCallback } from 'react';
import { useRepoStatus } from './RepoStatusContext';

/** Keeps the terminals of a repo (null: of all) known while this screen is in front. */
export function useWatch(key: string | null, on = true): void {
  const { watch } = useRepoStatus();
  useFocusEffect(useCallback(() => (on ? watch(key) : undefined), [watch, key, on]));
}
