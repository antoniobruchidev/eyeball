import { Redirect } from 'expo-router';
import { useServers } from '@/ServersContext';

export default function Index() {
  const { ready, servers } = useServers();
  if (!ready) return null;
  return <Redirect href={servers.length > 0 ? '/queue' : '/connect'} />;
}
