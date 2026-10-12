import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback } from 'react';
import { CheckPane } from '@/CheckPane';
import { useQueue } from '@/QueueContext';

export default function CheckScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { refresh } = useQueue();

  // The queue stops polling while this screen is up; check it's still open.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  return (
    <>
      <Stack.Screen options={{ title: `#${id}` }} />
      <CheckPane id={Number(id)} onDone={() => router.back()} leaveLabel="Back to queue" />
    </>
  );
}
