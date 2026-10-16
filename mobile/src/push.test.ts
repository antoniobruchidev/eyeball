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
  const { routeForNotification } = freshPush();
  it('opens the catch-up screen on the server that buzzed', () => {
    expect(routeForNotification({ server: ID_A, kind: 'reply' }, servers)).toBe(`/inbox?server=${ID_A}`);
  });
  it('opens the whole catch-up list for a server the app no longer knows', () => {
    expect(routeForNotification({ server: 'ffffffffffffffff', kind: 'permission' }, servers)).toBe('/inbox');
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
