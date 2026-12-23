import { router, useLocalSearchParams } from 'expo-router';
import { useCallback } from 'react';
import { ChatPage } from '@/ChatPage';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { chatHref } from '@/serverRoutes';
import { useWatch } from '@/useWatch';

/** The chat with Claude in the terminal that the address names. */
function SessionScreen({ repo }: { repo: OpenRepo }) {
  const { key } = repo;
  const { session, item } = useLocalSearchParams<{ session: string; item?: string }>();
  useWatch(key);
  const started = useCallback((id: string) => { if (id !== session) router.replace(chatHref(key, id) as never); }, [key, session]);
  return <ChatPage key={`${session} ${item ?? ''}`} repo={repo} session={session} item={item} onStarted={started} />;
}

export default repoScreen('claude', SessionScreen);
