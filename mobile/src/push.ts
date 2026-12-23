import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import { isRunning, serverOfBuzz } from './computers';
import { serverKey, type Server } from './servers';
import { serverHref } from './serverRoutes';
import type { Role } from './types';

/** Only the owner is buzzed: testers and probes have no inbox. */
export function shouldRegister(role: Role): boolean {
  return role === 'owner';
}

/** Where a tapped buzz opens: that server's catch-up list, all of them for an unknown server, nowhere for anything else.
 * A buzz names a server id, the routes a `serverKey`. */
export function routeForNotification(data: unknown, servers: Server[], computers: { id: string }[] = []): string | null {
  const server = (data as { server?: unknown } | null | undefined)?.server;
  if (typeof server !== 'string' || server === '') return null;
  const kind = (data as { kind?: unknown }).kind;
  if (computers.some((c) => c.id === server)) {
    // The computer itself speaks, about a device. Any of its running repos lists the devices. By `state`, as `off`
    // holds for all of them until the manager has answered, which it has not when the tap opens the app.
    const running = servers.find((s) => s.computer === server && isRunning(s));
    return running && kind === 'device' ? serverHref(serverKey(running), 'devices') : '/home';
  }
  const known = serverOfBuzz(servers, server);
  if (!known) return '/inbox';
  const key = serverKey(known);
  // A device knocking, or a room message: both belong to one server, so an unknown server falls back to the catch-up list.
  if (kind === 'device') return serverHref(key, 'devices');
  if (kind === 'file') return fileRoute(key);
  if (kind === 'message') return serverHref(key, 'room');
  return `/inbox?server=${encodeURIComponent(key)}`;
}

const fileRoute = (key: string) => `/file?server=${encodeURIComponent(key)}&latest=1`;

/** Where a buzz opens by itself, as it arrives with the app open: a sent file, for a known server, and nothing else. */
export function opensOnArrival(data: unknown, servers: Server[]): string | null {
  const server = (data as { server?: unknown } | null | undefined)?.server;
  const known = typeof server === 'string' ? serverOfBuzz(servers, server) : null;
  return known && (data as { kind?: unknown }).kind === 'file' ? fileRoute(serverKey(known)) : null;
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

/** Where the app opens: the server a cold-start tap names, else Home, or Connect with nothing paired at all. */
export function startRoute(tapData: unknown | undefined, servers: Server[], computers: { id: string }[] = []): string {
  if (servers.length === 0 && computers.length === 0) return '/connect';
  return (tapData !== undefined && routeForNotification(tapData, servers, computers)) || '/home';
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
