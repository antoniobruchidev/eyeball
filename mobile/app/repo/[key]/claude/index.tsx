import { useLocalSearchParams } from 'expo-router';
import { ClaudeHome } from '@/ClaudeHome';
import { repoScreen, type OpenRepo } from '@/RepoScreen';

function ClaudeScreen({ repo }: { repo: OpenRepo }) {
  const all = useLocalSearchParams<{ all?: string }>().all === '1';
  return <ClaudeHome key={String(all)} repo={repo} all={all} />;
}

export default repoScreen('claude', ClaudeScreen);
