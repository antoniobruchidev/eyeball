import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import type { Server } from './servers';

jest.mock('expo-notifications', () => ({
  getPermissionsAsync: jest.fn(),
  requestPermissionsAsync: jest.fn(),
  getExpoPushTokenAsync: jest.fn(),
  setNotificationChannelAsync: jest.fn(async () => null),
  setNotificationHandler: jest.fn(),
  AndroidImportance: { HIGH: 4 },
}));

jest.mock('expo-constants', () => ({
  __esModule: true,
  default: { expoConfig: { extra: { eas: { projectId: 'proj-123' } } } },
}));

const N = Notifications as jest.Mocked<typeof Notifications>;
const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const ID_A = 'aaaaaaaaaaaaaaaa';
const servers: Server[] = [
  { id: ID_A, project: 'proj', conn },
  { id: null, project: null, conn: { ...conn, host: '10.0.0.3' } },
];

// getPushToken caches per launch, so each test gets a fresh module.
function freshPush(): typeof import('./push') {
  let mod!: typeof import('./push');
  jest.isolateModules(() => { mod = require('./push'); });
  return mod;
}

function granted(status: 'granted' | 'denied' | 'undetermined') {
  return { status, granted: status === 'granted', canAskAgain: true, expires: 'never' } as never;
}

beforeEach(() => {
  jest.clearAllMocks();
  N.getExpoPushTokenAsync.mockResolvedValue({ type: 'expo', data: 'ExponentPushToken[abc]' });
});

describe('shouldRegister', () => {
  const { shouldRegister } = freshPush();
  it('registers the owner only', () => {
    expect(shouldRegister('owner')).toBe(true);
    expect(shouldRegister('tester')).toBe(false);
    expect(shouldRegister('probe')).toBe(false);
  });
});

describe('routeForNotification', () => {
  it('opens a sent file on its newest', () => {
    expect(freshPush().routeForNotification({ server: ID_A, kind: 'file' }, servers)).toBe(`/file?server=${ID_A}&latest=1`);
  });
  const { routeForNotification } = freshPush();
  it('opens the catch-up screen on the server that buzzed', () => {
    expect(routeForNotification({ server: ID_A, kind: 'reply' }, servers)).toBe(`/inbox?server=${ID_A}`);
  });
  it('opens the whole catch-up list for a server the app no longer knows', () => {
    expect(routeForNotification({ server: 'ffffffffffffffff', kind: 'permission' }, servers)).toBe('/inbox');
  });
  it('opens the dashboard of devices for a device buzz, and the room for a message', () => {
    expect(routeForNotification({ server: ID_A, kind: 'device' }, servers)).toBe(`/server/${ID_A}/devices`);
    expect(routeForNotification({ server: ID_A, kind: 'message' }, servers)).toBe(`/server/${ID_A}/room`);
  });
  it('sends a device or message buzz from an unknown server to the catch-up list', () => {
    expect(routeForNotification({ server: 'ffffffffffffffff', kind: 'device' }, servers)).toBe('/inbox');
    expect(routeForNotification({ server: 'ffffffffffffffff', kind: 'message' }, servers)).toBe('/inbox');
  });
  it('ignores anything that is not a buzz', () => {
    expect(routeForNotification(null, servers)).toBeNull();
    expect(routeForNotification(undefined, servers)).toBeNull();
    expect(routeForNotification('server', servers)).toBeNull();
    expect(routeForNotification({}, servers)).toBeNull();
    expect(routeForNotification({ server: 42 }, servers)).toBeNull();
    expect(routeForNotification({ server: '' }, servers)).toBeNull();
  });
  it('escapes the id into the query', () => {
    const odd: Server[] = [{ id: 'a&b', project: 'p', conn }];
    expect(routeForNotification({ server: 'a&b' }, odd)).toBe('/inbox?server=a%26b');
  });
});

describe('getPushToken', () => {
  it('returns the Expo token for the EAS project once permission is granted', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('granted'));
    const { getPushToken } = freshPush();
    expect(await getPushToken()).toBe('ExponentPushToken[abc]');
    expect(N.getExpoPushTokenAsync).toHaveBeenCalledWith({ projectId: 'proj-123' });
    expect(N.requestPermissionsAsync).not.toHaveBeenCalled();
  });

  it('asks at most once per launch, and a refusal is not asked again', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('undetermined'));
    N.requestPermissionsAsync.mockResolvedValue(granted('denied'));
    const { getPushToken } = freshPush();
    expect(await getPushToken()).toBeNull();
    expect(await getPushToken()).toBeNull();
    expect(N.requestPermissionsAsync).toHaveBeenCalledTimes(1);
    expect(N.getExpoPushTokenAsync).not.toHaveBeenCalled();
  });

  it('computes the token once', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('granted'));
    const { getPushToken } = freshPush();
    await Promise.all([getPushToken(), getPushToken()]);
    await getPushToken();
    expect(N.getExpoPushTokenAsync).toHaveBeenCalledTimes(1);
  });

  it('is null where no token can be had (a simulator)', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('granted'));
    N.getExpoPushTokenAsync.mockRejectedValue(new Error('Must use physical device'));
    const { getPushToken } = freshPush();
    expect(await getPushToken()).toBeNull();
  });

  it('creates the default Android channel before asking for the token', async () => {
    const os = Platform.OS;
    Object.defineProperty(Platform, 'OS', { value: 'android', configurable: true });
    try {
      N.getPermissionsAsync.mockResolvedValue(granted('granted'));
      const { getPushToken } = freshPush();
      await getPushToken();
      expect(N.setNotificationChannelAsync).toHaveBeenCalledWith('default', { name: 'Claude', importance: 4 });
      expect(N.setNotificationChannelAsync.mock.invocationCallOrder[0])
        .toBeLessThan(N.getExpoPushTokenAsync.mock.invocationCallOrder[0]);
    } finally {
      Object.defineProperty(Platform, 'OS', { value: os, configurable: true });
    }
  });
});

describe('knownPushToken', () => {
  it('never asks for permission', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('undetermined'));
    const { knownPushToken } = freshPush();
    expect(await knownPushToken()).toBeNull();
    expect(N.requestPermissionsAsync).not.toHaveBeenCalled();
  });
  it('reuses the token already fetched this launch', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('granted'));
    const { getPushToken, knownPushToken } = freshPush();
    await getPushToken();
    expect(await knownPushToken()).toBe('ExponentPushToken[abc]');
    expect(N.getExpoPushTokenAsync).toHaveBeenCalledTimes(1);
  });
});

describe('quietForeground', () => {
  it('shows, sounds and badges nothing while the app is open', async () => {
    const { quietForeground } = freshPush();
    quietForeground();
    const handler = N.setNotificationHandler.mock.calls[0][0]!;
    expect(await handler.handleNotification({} as never)).toEqual({
      shouldShowBanner: false, shouldShowList: false, shouldPlaySound: false, shouldSetBadge: false,
    });
  });
});

describe('a paired computer', () => {
  const { routeForNotification, opensOnArrival, startRoute } = freshPush();
  const M = 'abcdef0123456789';
  const key = `${ID_A}@${M}.my-app`;
  const repo: Server = { id: ID_A, project: 'proj', conn: { ...conn, port: 7400 }, key, computer: M, slug: 'my-app', state: 'running' };
  const both = [...servers, repo];
  it('a buzz means its repo rather than a single one with the same id', () => {
    expect(routeForNotification({ server: ID_A, kind: 'reply' }, both)).toBe(`/inbox?server=${encodeURIComponent(key)}`);
    expect(routeForNotification({ server: ID_A, kind: 'message' }, both)).toBe(`/server/${encodeURIComponent(key)}/room`);
    expect(opensOnArrival({ server: ID_A, kind: 'file' }, both)).toBe(`/file?server=${encodeURIComponent(key)}&latest=1`);
  });
  it('a waiting device opens the devices of a running repo of that computer, else Home', () => {
    expect(routeForNotification({ server: M, kind: 'device' }, both, [{ id: M }])).toBe(`/server/${encodeURIComponent(key)}/devices`);
    // With the app closed until now, nothing has been let in yet.
    expect(startRoute({ server: M, kind: 'device' }, [{ ...repo, off: true }], [{ id: M }])).toBe(`/server/${encodeURIComponent(key)}/devices`);
    expect(routeForNotification({ server: M, kind: 'device' }, [{ ...repo, state: 'stopped', off: true }], [{ id: M }])).toBe('/home');
    expect(routeForNotification({ server: M, kind: 'lockout' }, both, [{ id: M }])).toBe('/home');
  });
  it('a computer without repos opens Home, not Connect', () => {
    expect(startRoute(undefined, [], [{ id: M }])).toBe('/home');
  });
});

describe('startRoute', () => {
  const { startRoute } = freshPush();
  it('opens Home, or Connect with no servers, when no tap started the app', () => {
    expect(startRoute(undefined, servers)).toBe('/home');
    expect(startRoute(undefined, [])).toBe('/connect');
  });
  it('opens the catch-up screen a cold-start tap names', () => {
    expect(startRoute({ server: ID_A, kind: 'reply' }, servers)).toBe(`/inbox?server=${ID_A}`);
    expect(startRoute({ server: 'ffffffffffffffff' }, servers)).toBe('/inbox');
  });
  it('opens a sent file on its newest', () => {
    expect(startRoute({ server: ID_A, kind: 'file' }, servers)).toBe(`/file?server=${ID_A}&latest=1`);
  });
  it('falls back to Home for a tap that is not a buzz', () => {
    expect(startRoute({ foo: 1 }, servers)).toBe('/home');
    expect(startRoute(null, servers)).toBe('/home');
  });
  it('sends a tap to Connect when there are no servers', () => {
    expect(startRoute({ server: ID_A }, [])).toBe('/connect');
  });
});

describe('claimTap', () => {
  it('claims each response once', () => {
    const { claimTap } = freshPush();
    const r = { notification: { request: { identifier: 'n1' } } };
    expect(claimTap(r)).toBe(true);
    expect(claimTap(r)).toBe(false);
    expect(claimTap({ notification: { request: { identifier: 'n2' } } })).toBe(true);
  });
});

describe('getPushToken retries', () => {
  it('retries after a failed token fetch, but not after a refusal', async () => {
    N.getPermissionsAsync.mockResolvedValue(granted('granted'));
    N.getExpoPushTokenAsync.mockRejectedValueOnce(new Error('network'));
    const { getPushToken } = freshPush();
    expect(await getPushToken()).toBeNull();
    expect(await getPushToken()).toBe('ExponentPushToken[abc]');
    expect(N.getExpoPushTokenAsync).toHaveBeenCalledTimes(2);
  });
});

describe('opensOnArrival', () => {
  const { opensOnArrival } = freshPush();
  it('opens a sent file for a known server', () => {
    expect(opensOnArrival({ server: ID_A, kind: 'file' }, servers)).toBe(`/file?server=${ID_A}&latest=1`);
  });
  it('leaves every other kind and unknown servers alone', () => {
    expect(opensOnArrival({ server: ID_A, kind: 'reply' }, servers)).toBeNull();
    expect(opensOnArrival({ server: 'ffffffffffffffff', kind: 'file' }, servers)).toBeNull();
    expect(opensOnArrival(null, servers)).toBeNull();
  });
});
