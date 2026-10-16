import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import type { Server } from './servers';
import type { Role } from './types';

/** Only the owner is buzzed: testers and probes have no inbox. */
export function shouldRegister(role: Role): boolean {
  return role === 'owner';
}

/** Where a tapped buzz opens: that server's catch-up list, all of them for an unknown server, nowhere for anything else. */
export function routeForNotification(data: unknown, servers: Server[]): string | null {
  const server = (data as { server?: unknown } | null | undefined)?.server;
  if (typeof server !== 'string' || server === '') return null;
  return servers.some((s) => s.id === server) ? `/inbox?server=${encodeURIComponent(server)}` : '/inbox';
}

/** A buzz arriving while the app is open shows nothing: the app is already on screen. */
export function quietForeground(): void {
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowBanner: false,
      shouldShowList: false,
      shouldPlaySound: false,
      shouldSetBadge: false,
    }),
  });
}

async function tokenIfAllowed(ask: boolean): Promise<string | null> {
  try {
    // Android shows nothing without a channel, and asks for permission only once one exists.
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync('default', {
        name: 'Claude',
        importance: Notifications.AndroidImportance.HIGH,
      });
    }
    let { granted } = await Notifications.getPermissionsAsync();
    if (!granted && ask) granted = (await Notifications.requestPermissionsAsync()).granted;
    if (!granted) return null;
    const projectId = (Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined)?.eas?.projectId;
    return (await Notifications.getExpoPushTokenAsync({ projectId })).data;
  } catch {
    // A simulator, or no network to reach Expo: no buzzes this launch.
    return null;
  }
}

let pushToken: Promise<string | null> | null = null;

/** This device's Expo push token, worked out once per launch (asking permission at most once); null when refused or unavailable. */
export function getPushToken(): Promise<string | null> {
  pushToken ??= tokenIfAllowed(true);
  return pushToken;
}

/** The token without ever asking for permission: for unregistering, which must not prompt. */
export function knownPushToken(): Promise<string | null> {
  return pushToken ?? tokenIfAllowed(false);
}
