import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import type { Server } from './servers';
import { serverHref } from './serverRoutes';
import type { Role } from './types';

/** Only the owner is buzzed: testers and probes have no inbox. */
export function shouldRegister(role: Role): boolean {
  return role === 'owner';
}

/** Where a tapped buzz opens: that server's catch-up list, all of them for an unknown server, nowhere for anything else. */
export function routeForNotification(data: unknown, servers: Server[]): string | null {
  const server = (data as { server?: unknown } | null | undefined)?.server;
  if (typeof server !== 'string' || server === '') return null;
  const known = servers.some((s) => s.id === server);
  const kind = (data as { kind?: unknown }).kind;
  // A device knocking, or a room message: both belong to one server, so an unknown server falls back to the catch-up list.
  if (known && kind === 'device') return serverHref(server, 'devices');
  if (known && kind === 'file') return fileRoute(server);
  if (known && kind === 'message') return serverHref(server, 'room');
  return known ? `/inbox?server=${encodeURIComponent(server)}` : '/inbox';
}

const fileRoute = (server: string) => `/file?server=${encodeURIComponent(server)}&latest=1`;

/** Where a buzz opens by itself, as it arrives with the app open: a sent file, for a known server, and nothing else. */
export function opensOnArrival(data: unknown, servers: Server[]): string | null {
  const server = (data as { server?: unknown } | null | undefined)?.server;
  if (typeof server !== 'string' || !servers.some((s) => s.id === server)) return null;
  return (data as { kind?: unknown }).kind === 'file' ? fileRoute(server) : null;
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

/** A tap is acted on once, whether it reaches the start route or the listener first. */
const claimedTaps = new Set<string>();

/** True the first time a notification response is claimed, false after. */
export function claimTap(response: { notification: { request: { identifier: string } } }): boolean {
  const id = response.notification.request.identifier;
  if (claimedTaps.has(id)) return false;
  claimedTaps.add(id);
  return true;
}

/** Where the app opens: the server a cold-start tap names, else Home, or Connect with no servers at all. */
export function startRoute(tapData: unknown | undefined, servers: Server[]): string {
  if (servers.length === 0) return '/connect';
  return (tapData !== undefined && routeForNotification(tapData, servers)) || '/home';
}

/** Null when permission is refused; throws when the token can't be had (a simulator, no network). */
async function tokenIfAllowed(ask: boolean): Promise<string | null> {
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
}

let pushToken: Promise<string | null> | null = null;

/**
 * This device's Expo push token, worked out once per launch (asking permission at most once).
 * Null when refused, which holds for the launch; null when unavailable, which a later call retries.
 */
export function getPushToken(): Promise<string | null> {
  pushToken ??= tokenIfAllowed(true).catch(() => {
    pushToken = null;
    return null;
  });
  return pushToken;
}

/** The token without ever asking for permission: for unregistering, which must not prompt. */
export function knownPushToken(): Promise<string | null> {
  return pushToken ?? tokenIfAllowed(false).catch(() => null);
}
