import { Redirect } from 'expo-router';
import { useQueue } from '@/QueueContext';

export default function Index() {
  const { ready, conn } = useQueue();
  if (!ready) return null;
  return <Redirect href={conn ? '/queue' : '/connect'} />;
}
