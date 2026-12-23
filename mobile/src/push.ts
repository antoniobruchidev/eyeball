import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import { serverOfBuzz } from './computers';
import { serverKey, type Server } from './servers';
import { computerHref, mayOpen, repoHref, type RepoPage } from './serverRoutes';
import type { Role } from './types';

/** Only the owner is buzzed: testers and probes have no inbox. */
export function shouldRegister(role: Role): boolean {
  return role === 'owner';
}

const PAGES: Record<string, RepoPage> = {
  // The question is on the same page as the replies, with the way to its terminal.
  permission: 'claude', reply: 'claude', file: 'file', message: 'room', device: 'device', lockout: 'device',
};

/** Where a tapped buzz opens: the page of what it is about, For you when the phone no longer has its repo or computer,
 * nowhere for anything that is no buzz. A buzz names a server id, the routes a `serverKey`. */
export function routeForNotification(
  data: unknown, servers: Server[], computers: { id: string }[] = [], roles: Record<string, Role> = {},
): string | null {
  const { server, kind } = (data ?? {}) as { server?: unknown; kind?: unknown };
  if (typeof server !== 'string' || server === '') return null;
  // The computer itself speaks, about a device.
  if (computers.some((c) => c.id === server)) return computerHref(server);
  const known = serverOfBuzz(servers, server);
  if (!known) return '/';
  const key = serverKey(known);
  const page = typeof kind === 'string' && Object.hasOwn(PAGES, kind) ? PAGES[kind] : undefined;
  // A role not known yet is waited for on the page itself.
  if (page === undefined || (roles[key] !== undefined && !mayOpen(roles[key], page))) return repoHref(key);
  return repoHref(key, page, page === 'file' ? { latest: '1' } : {});
}

/** Where a buzz opens by itself, as it arrives with the app open: a sent file, for a known repo, and nothing else. */
export function opensOnArrival(data: unknown, servers: Server[]): string | null {
  const { server, kind } = (data ?? {}) as { server?: unknown; kind?: unknown };
  const known = typeof server === 'string' ? serverOfBuzz(servers, server) : null;
  return known && kind === 'file' ? repoHref(serverKey(known), 'file', { latest: '1' }) : null;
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

/** A tap is acted on once, whether the listener or the look at start finds it first. */
const claimedTaps = new Set<string>();

/** True the first time a notification response is claimed, false after. */
export function claimTap(response: { notification: { request: { identifier: string } } }): boolean {
  const id = response.notification.request.identifier;
  if (claimedTaps.has(id)) return false;
  claimedTaps.add(id);
  return true;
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
