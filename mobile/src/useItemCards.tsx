import { router } from 'expo-router';
import { useState, type ReactElement } from 'react';
import { describeError, getInboxItem, type InboxItem } from './api';
import { InboxItemCard } from './InboxItemCard';
import { itemRoute } from './inbox';
import type { OpenRepo } from './RepoScreen';
import { useServers } from './ServersContext';
import type { useReadAloud } from './useReadAloud';

/** What Claude left that no message of a chat stands for, as cards. `kept`: replies read here; they are off the list
 * at the computer, and stay while the page is open. */
export function useItemCards({ key, conn }: OpenRepo, { state, dispatch, play }: ReturnType<typeof useReadAloud>): {
  card: (item: InboxItem) => ReactElement; kept: InboxItem[]; error: string | null;
} {
  const { dismiss } = useServers();
  const [read, setRead] = useState<{ item: InboxItem; whole: string }[]>([]);
  const [error, setError] = useState<string | null>(null);

  const attempt = (work: () => Promise<void>) => { setError(null); work().catch((e) => setError(describeError(e))); };
  const open = (item: InboxItem) => {
    const route = itemRoute(key, item);
    if (route) router.push(route as never);
    else attempt(() => play(item));
  };
  const show = (item: InboxItem) => attempt(async () => {
    const whole = (await getInboxItem(conn, item.id)).markdown ?? '';
    setRead((prev) => [...prev.filter((r) => r.item.id !== item.id), { item, whole }]);
    dismiss(key, item.id);
  });
  const remove = (item: InboxItem) => {
    if (state.reply?.id === item.id) dispatch({ type: 'close' });
    setRead((prev) => prev.filter((r) => r.item.id !== item.id));
    dismiss(key, item.id);
  };
  return {
    card: (item) => (
      <InboxItemCard key={item.id} item={item} playing={state.reply?.id === item.id} whole={read.find((r) => r.item.id === item.id)?.whole}
        onOpen={() => open(item)} onRead={item.kind === 'reply' ? () => show(item) : undefined} onDismiss={() => remove(item)} />
    ),
    kept: read.map((r) => r.item),
    error,
  };
}
