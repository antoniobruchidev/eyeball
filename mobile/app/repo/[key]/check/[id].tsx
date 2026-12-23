import { router, Stack, useFocusEffect, useLocalSearchParams, useNavigation } from 'expo-router';
import { useCallback } from 'react';
import { CheckPane } from '@/CheckPane';
import { useQueue } from '@/QueueContext';
import { repoScreen, type OpenRepo } from '@/RepoScreen';

function CheckScreen({ repo }: { repo: OpenRepo }) {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { refresh } = useQueue();
  const navigation = useNavigation();

  // The verdict may have been given elsewhere meanwhile.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  // An answer that comes late must not close what was opened since.
  return (
    <>
      <Stack.Screen options={{ title: `#${id}, ${repo.name}` }} />
      <CheckPane repo={repo} id={Number(id)} onDone={() => { if (navigation.isFocused()) router.back(); }} leaveLabel="Back" />
    </>
  );
}

export default repoScreen('check', CheckScreen);
