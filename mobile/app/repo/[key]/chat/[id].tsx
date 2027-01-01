import { useLocalSearchParams } from 'expo-router';
import { AgentChatPage } from '@/AgentChatPage';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { useWatch } from '@/useWatch';

/** The chat of the dashboard that the address names. */
function ChatScreen({ repo }: { repo: OpenRepo }) {
  const { id, item } = useLocalSearchParams<{ id: string; item?: string }>();
  useWatch(repo.key);
  return <AgentChatPage key={`${id} ${item ?? ''}`} repo={repo} id={id} item={item} />;
}

export default repoScreen('chat', ChatScreen);
