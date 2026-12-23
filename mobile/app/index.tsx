import * as Notifications from 'expo-notifications';
import { Redirect } from 'expo-router';
import { useRef } from 'react';
import { claimTap, startRoute } from '@/push';
import { useServers } from '@/ServersContext';

export default function Index() {
  const { ready, servers, computers } = useServers();
  // Worked out once: a cold-start tap goes straight to its catch-up screen, in one navigation.
  const href = useRef<string | null>(null);
  if (!ready) return null;
  if (href.current === null) {
    const tap = Notifications.getLastNotificationResponse();
    const fresh = tap !== null && claimTap(tap);
    if (fresh) Notifications.clearLastNotificationResponse();
    href.current = startRoute(fresh ? tap.notification.request.content.data : undefined, servers, computers);
  }
  return <Redirect href={href.current} />;
}
