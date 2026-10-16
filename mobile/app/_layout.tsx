import * as Notifications from 'expo-notifications';
import { Stack, useRouter } from 'expo-router';
import * as ScreenOrientation from 'expo-screen-orientation';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useRef } from 'react';
import { Dimensions } from 'react-native';
import { isPhone } from '@/layout';
import { quietForeground, routeForNotification } from '@/push';
import { QueueProvider } from '@/QueueContext';
import { ServersProvider, useServers } from '@/ServersContext';
import { useColors } from '@/theme';

quietForeground();

/** A tapped buzz opens the catch-up screen, and only that: nothing starts playing. */
function NotificationTaps() {
  const router = useRouter();
  const { ready, servers } = useServers();
  const serversRef = useRef(servers);
  serversRef.current = servers;
  // The cold-start tap can also reach the listener; open it once.
  const handled = useRef(new Set<string>());

  useEffect(() => {
    if (!ready) return;
    const open = (response: Notifications.NotificationResponse) => {
      const id = response.notification.request.identifier;
      if (handled.current.has(id)) return;
      handled.current.add(id);
      const route = routeForNotification(response.notification.request.content.data, serversRef.current);
      if (route) router.push(route);
    };
    const last = Notifications.getLastNotificationResponse();
    if (last) {
      open(last);
      Notifications.clearLastNotificationResponse();
    }
    const sub = Notifications.addNotificationResponseReceivedListener(open);
    return () => sub.remove();
  }, [ready, router]);

  return null;
}

export default function RootLayout() {
  // Tablets rotate freely; phones keep the portrait layout they were built for.
  useEffect(() => {
    const { width, height } = Dimensions.get('screen');
    if (isPhone(width, height)) {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    }
  }, []);
  const colors = useColors();
  return (
    <ServersProvider>
      <QueueProvider>
        <StatusBar style="auto" />
        <NotificationTaps />
        <Stack
          screenOptions={{
            headerStyle: { backgroundColor: colors.page },
            headerTintColor: colors.text,
            contentStyle: { backgroundColor: colors.page },
          }}
        >
          <Stack.Screen name="index" options={{ headerShown: false }} />
          <Stack.Screen name="connect" options={{ title: 'Connect' }} />
          <Stack.Screen name="queue" options={{ title: 'Eyeball' }} />
          <Stack.Screen name="check/[id]" options={{ title: 'Check' }} />
          <Stack.Screen name="terminal" options={{ title: 'Terminal' }} />
        </Stack>
      </QueueProvider>
    </ServersProvider>
  );
}
