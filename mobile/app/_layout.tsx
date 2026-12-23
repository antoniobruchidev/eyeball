import * as Notifications from 'expo-notifications';
import { Stack, useRouter } from 'expo-router';
import * as ScreenOrientation from 'expo-screen-orientation';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useRef } from 'react';
import { AppState, Dimensions } from 'react-native';
import { isPhone } from '@/layout';
import { claimTap, opensOnArrival, quietForeground, routeForNotification } from '@/push';
import { QueueProvider } from '@/QueueContext';
import { ServersProvider, useServers } from '@/ServersContext';
import { TerminalLockProvider } from '@/TerminalLockContext';
import { useColors } from '@/theme';

quietForeground();

/** A buzz tapped while the app runs opens the catch-up screen, and only that: nothing starts playing. The cold-start tap is index's. */
function NotificationTaps() {
  const router = useRouter();
  const { ready, servers, computers } = useServers();
  const computersRef = useRef(computers);
  computersRef.current = computers;
  const serversRef = useRef(servers);
  serversRef.current = servers;
  useEffect(() => {
    if (!ready) return;
    const open = (response: Notifications.NotificationResponse) => {
      if (!claimTap(response)) return;
      const route = routeForNotification(response.notification.request.content.data, serversRef.current, computersRef.current);
      if (route) router.push(route);
    };
    // A sent file opens by itself when it arrives with the app in front; it was not shown as a banner.
    const arrived = (n: Notifications.Notification) => {
      // Only in front: a notification received in the background is the tap's to open.
      if (AppState.currentState !== 'active') return;
      const route = opensOnArrival(n.request.content.data, serversRef.current);
      if (route) router.push(route as never);
    };
    const sub = Notifications.addNotificationResponseReceivedListener(open);
    const sub2 = Notifications.addNotificationReceivedListener(arrived);
    return () => { sub.remove(); sub2.remove(); };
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
        <TerminalLockProvider>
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
            <Stack.Screen name="home" options={{ title: 'Eyeball' }} />
            {/* Its title and header buttons are the server layout's own: it knows which server it shows. */}
            <Stack.Screen name="server/[key]" options={{ title: '' }} />
            <Stack.Screen name="check/[id]" options={{ title: 'Check' }} />
            <Stack.Screen name="inbox" options={{ title: 'Catch up' }} />
            <Stack.Screen name="file" options={{ title: 'File' }} />
          </Stack>
        </TerminalLockProvider>
      </QueueProvider>
    </ServersProvider>
  );
}
