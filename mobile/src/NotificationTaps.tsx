import * as Notifications from 'expo-notifications';
import { useRouter } from 'expo-router';
import { useEffect, useRef } from 'react';
import { AppState } from 'react-native';
import { claimTap, opensOnArrival, routeForNotification } from './push';
import { useServers } from './ServersContext';
import { openFromOutside } from './tapRoute';
import { holdsRecording, leaveThen } from './unsent';

/** A tapped buzz opens what it is about, whether the app was running or the tap started it. Nothing starts playing. */
export function NotificationTaps() {
  const router = useRouter();
  const { ready, servers, computers, roles } = useServers();
  const now = useRef({ servers, computers, roles });
  now.current = { servers, computers, roles };
  useEffect(() => {
    if (!ready) return;
    const open = (response: Notifications.NotificationResponse) => {
      if (!claimTap(response)) return;
      const { servers: s, computers: c, roles: r } = now.current;
      const route = routeForNotification(response.notification.request.content.data, s, c, r);
      if (route) leaveThen(() => openFromOutside(router, route), 'buzz');
    };
    // A sent file opens by itself when it arrives with the app in front; it was not shown as a banner. What was open
    // stays under it.
    const arrived = (n: Notifications.Notification) => {
      // Only in front: a notification received in the background is the tap's to open.
      if (AppState.currentState !== 'active') return;
      const route = opensOnArrival(n.request.content.data, now.current.servers);
      // Nor does it come between the person and a recording: it waits in For you.
      if (route && !holdsRecording()) router.push(route as never);
    };
    const first = Notifications.getLastNotificationResponse();
    if (first) {
      Notifications.clearLastNotificationResponse();
      open(first);
    }
    const sub = Notifications.addNotificationResponseReceivedListener(open);
    const sub2 = Notifications.addNotificationReceivedListener(arrived);
    return () => { sub.remove(); sub2.remove(); };
  }, [ready, router]);

  return null;
}
