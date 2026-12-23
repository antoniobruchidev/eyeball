import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback } from 'react';
import { CheckPane } from '@/CheckPane';
import { useQueue } from '@/QueueContext';
import { repoScreen, type OpenRepo } from '@/RepoScreen';

function CheckScreen({ repo }: { repo: OpenRepo }) {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { refresh } = useQueue();

  // The verdict may have been given elsewhere meanwhile.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  return (
    <>
      <Stack.Screen options={{ title: `#${id}, ${repo.name}` }} />
      <CheckPane id={Number(id)} onDone={() => router.back()} leaveLabel="Back" />
    </>
  );
}

export default repoScreen('check', CheckScreen);
