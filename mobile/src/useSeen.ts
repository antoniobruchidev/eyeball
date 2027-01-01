import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef } from 'react';
import { AppState, type ViewToken } from 'react-native';

/** Seen for this long, and either whole or over a third of the screen. */
export const SEEN = { minimumViewTime: 500, viewAreaCoveragePercentThreshold: 33 };

/** What of a list is on the screen of an app in front: `read` is told the ids, also when `entries` or `changed` change
 * under them. Give the list the result as `onViewableItemsChanged`, with `SEEN`. */
export function useSeen<T extends { id: string }>(entries: T[], read: (ids: string[]) => void, changed?: string) {
  const front = useRef(false);
  const inView = useRef<string[]>([]);
  const latest = useRef(read);
  latest.current = read;
  const mark = useCallback(() => {
    if (front.current && AppState.currentState === 'active') latest.current(inView.current);
  }, []);
  const onViewable = useCallback(({ viewableItems }: { viewableItems: ViewToken<T>[] }) => {
    inView.current = viewableItems.map((v) => v.item.id);
    mark();
  }, [mark]);
  useEffect(mark, [entries, changed, mark]);
  useFocusEffect(useCallback(() => {
    front.current = true;
    mark();
    const sub = AppState.addEventListener('change', mark);
    return () => { front.current = false; sub.remove(); };
  }, [mark]));
  return onViewable;
}
