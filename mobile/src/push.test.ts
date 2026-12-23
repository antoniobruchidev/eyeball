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
  it.each([
    ['reply', `/repo/${ID_A}/claude`],
    ['permission', `/repo/${ID_A}/claude`],
    ['file', `/repo/${ID_A}/file?latest=1`],
    ['message', `/repo/${ID_A}/room`],
    ['device', `/repo/${ID_A}/device`],
    ['lockout', `/repo/${ID_A}/device`],
    // A kind of a later version: at least the right repo.
    ['something new', `/repo/${ID_A}`],
  ])('a buzz of kind %s opens %s', (kind, route) => {
    expect(routeForNotification({ server: ID_A, kind }, servers)).toBe(route);
    expect(routeForNotification({ server: ID_A, kind }, servers, [], { [ID_A]: 'owner' })).toBe(route);
  });
  it('a buzz for a repo that is gone opens For you, whatever its kind', () => {
    for (const kind of ['reply', 'permission', 'file', 'message', 'device', 'lockout']) {
      expect(routeForNotification({ server: 'ffffffffffffffff', kind }, servers)).toBe('/');
    }
  });
  it('a tester or probe is not sent to a page it may not open', () => {
    for (const role of ['tester', 'probe'] as const) {
      expect(routeForNotification({ server: ID_A, kind: 'device' }, servers, [], { [ID_A]: role })).toBe(`/repo/${ID_A}`);
      expect(routeForNotification({ server: ID_A, kind: 'message' }, servers, [], { [ID_A]: role })).toBe(`/repo/${ID_A}/room`);
    }
  });
  it('ignores anything that is not a buzz', () => {
    for (const data of [null, undefined, 'server', {}, { server: 42 }, { server: '' }]) {
      expect(routeForNotification(data, servers)).toBeNull();
    }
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
  const { routeForNotification, opensOnArrival } = freshPush();
  const M = 'abcdef0123456789';
  const key = `${ID_A}@${M}.my-app`;
  const at = `/repo/${encodeURIComponent(key)}`;
  const repo: Server = { id: ID_A, project: 'proj', conn: { ...conn, port: 7400 }, key, computer: M, slug: 'my-app', state: 'running' };
  const both = [...servers, repo];
  it('a buzz means its repo rather than a single one with the same id', () => {
    expect(routeForNotification({ server: ID_A, kind: 'reply' }, both)).toBe(`${at}/claude`);
    expect(routeForNotification({ server: ID_A, kind: 'message' }, both)).toBe(`${at}/room`);
    expect(opensOnArrival({ server: ID_A, kind: 'file' }, both)).toBe(`${at}/file?latest=1`);
  });
  it('a waiting or locked out device opens the page of the computer, also when none of its repos runs', () => {
    for (const kind of ['device', 'lockout']) {
      expect(routeForNotification({ server: M, kind }, both, [{ id: M }])).toBe(`/computer/${M}`);
      expect(routeForNotification({ server: M, kind }, [], [{ id: M }])).toBe(`/computer/${M}`);
    }
  });
  it('a buzz of a computer that was removed opens For you', () => {
    expect(routeForNotification({ server: M, kind: 'device' }, servers, [])).toBe('/');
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
    expect(opensOnArrival({ server: ID_A, kind: 'file' }, servers)).toBe(`/repo/${ID_A}/file?latest=1`);
  });
  it('leaves every other kind and unknown servers alone', () => {
    expect(opensOnArrival({ server: ID_A, kind: 'reply' }, servers)).toBeNull();
    expect(opensOnArrival({ server: 'ffffffffffffffff', kind: 'file' }, servers)).toBeNull();
    expect(opensOnArrival(null, servers)).toBeNull();
  });
});
