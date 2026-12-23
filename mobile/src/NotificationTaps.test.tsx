import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { NotificationTaps } from './NotificationTaps';

const mockRouter = { canDismiss: () => true, dismissAll: jest.fn(), navigate: jest.fn(), push: jest.fn() };
const mockServers = { ready: false, servers: [] as unknown[], computers: [] as unknown[], roles: {} };
const mockPush: { tap?: (r: unknown) => void; arrive?: (n: unknown) => void; last: unknown } = { last: null };
jest.mock('expo-router', () => ({ useRouter: () => mockRouter }));
const mockUnsent = { held: false };
jest.mock('./unsent', () => ({ holdsRecording: () => mockUnsent.held, leaveThen: (go: () => void, _from: string) => { if (!mockUnsent.held) go(); } }));
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
jest.mock('expo-notifications', () => ({
  setNotificationHandler: jest.fn(),
  getLastNotificationResponse: () => mockPush.last,
  clearLastNotificationResponse: () => { mockPush.last = null; },
  addNotificationResponseReceivedListener: (f: (r: unknown) => void) => { mockPush.tap = f; return { remove: jest.fn() }; },
  addNotificationReceivedListener: (f: (n: unknown) => void) => { mockPush.arrive = f; return { remove: jest.fn() }; },
}));

const conn = { host: 'my-box.example.ts.net', port: 7317, token: 't', secure: true };
const ID = 'aaaaaaaaaaaaaaaa';
let n = 0;
const notification = (data: object) => ({ date: 1, request: { identifier: `n${(n += 1)}`, content: { data } } });
const tapOn = (data: object) => ({ actionIdentifier: 'default', notification: notification(data) });
let tree: ReactTestRenderer;
const show = async (ready: boolean) => {
  Object.assign(mockServers, { ready, servers: [{ id: ID, project: 'my-app', conn }], computers: [{ id: 'm1' }], roles: { [ID]: 'owner' } });
  await act(async () => { if (tree) tree.update(<NotificationTaps />); else tree = create(<NotificationTaps />); });
};

beforeEach(() => {
  mockRouter.dismissAll.mockReset();
  mockRouter.navigate.mockReset();
  mockRouter.push.mockReset();
  mockPush.last = null;
  mockUnsent.held = false;
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(() => { act(() => tree.unmount()); tree = undefined as never; });

const EVERY: [string, string, string][] = [
  ['reply', ID, `/repo/${ID}/claude`], ['permission', ID, `/repo/${ID}/claude`], ['message', ID, `/repo/${ID}/room`],
  ['file', ID, `/repo/${ID}/file?latest=1`], ['device', ID, `/repo/${ID}/device`], ['lockout', 'm1', '/computer/m1'], ['device', 'm1', '/computer/m1'],
];

it.each(EVERY)('a buzz of kind %s from %s opens its item, warm and cold, with For you beneath', async (kind, server, route) => {
  mockPush.last = tapOn({ server, kind });
  await show(false);
  expect(mockRouter.push).not.toHaveBeenCalled();
  await show(true);
  expect(mockRouter.dismissAll).toHaveBeenCalledTimes(1);
  expect(mockRouter.navigate.mock.calls).toEqual([['/']]);
  expect(mockRouter.push.mock.calls).toEqual([[route]]);
  act(() => mockPush.tap!(tapOn({ server, kind })));
  expect(mockRouter.dismissAll).toHaveBeenCalledTimes(2);
  expect(mockRouter.push.mock.calls).toEqual([[route], [route]]);
});

it('one tap opens one page, also when it is told twice', async () => {
  const tap = tapOn({ server: ID, kind: 'reply' });
  mockPush.last = tap;
  await show(true);
  act(() => mockPush.tap!(tap));
  expect(mockRouter.push).toHaveBeenCalledTimes(1);
});

it('a buzz for something gone opens For you', async () => {
  await show(true);
  act(() => mockPush.tap!(tapOn({ server: 'ffffffffffffffff', kind: 'reply' })));
  expect(mockRouter.dismissAll).toHaveBeenCalledTimes(1);
  expect(mockRouter.navigate.mock.calls).toEqual([['/']]);
  expect(mockRouter.push).not.toHaveBeenCalled();
});

it('a file that arrives with the app in front opens on top of what is there', async () => {
  await show(true);
  act(() => mockPush.arrive!(notification({ server: ID, kind: 'file' })));
  expect(mockRouter.dismissAll).not.toHaveBeenCalled();
  expect(mockRouter.push.mock.calls).toEqual([[`/repo/${ID}/file?latest=1`]]);
});

it('takes nobody away from a recording that was not sent', async () => {
  await show(true);
  mockUnsent.held = true;
  act(() => mockPush.arrive!(notification({ server: ID, kind: 'file' })));
  act(() => mockPush.tap!(tapOn({ server: ID, kind: 'reply' })));
  expect(mockRouter.dismissAll).not.toHaveBeenCalled();
  expect(mockRouter.push).not.toHaveBeenCalled();
});
