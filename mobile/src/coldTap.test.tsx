import { useEffect, useState } from 'react';
import { AppState, Text } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { NotificationTaps } from './NotificationTaps';
import { QueueProvider } from './QueueContext';
import { repoScreen } from './RepoScreen';
import { RepoStatusProvider } from './RepoStatusContext';
import { ServersProvider } from './ServersContext';
import { TerminalLockProvider } from './TerminalLockContext';

/** The whole way of a tap that starts the app: from the notification to the page, with nothing known but what is stored. */
const mockNav = { path: '/', look: new Set<() => void>(), go(to: string) { mockNav.path = to; for (const f of mockNav.look) f(); } };
jest.mock('expo-router', () => {
  const { useEffect: effect } = jest.requireActual('react');
  const router = {
    canDismiss: () => mockNav.path !== '/', dismissAll: () => mockNav.go('/'),
    navigate: (to: string) => mockNav.go(to), push: (to: string) => mockNav.go(to), replace: (to: string) => mockNav.go(to),
  };
  return {
    router, useRouter: () => router, Stack: { Screen: () => null }, useNavigation: () => ({}),
    useLocalSearchParams: () => ({ key: mockNav.path.split('/')[2] }), useFocusEffect: (f: () => void) => effect(f, [f]),
  };
});
jest.mock('expo-secure-store', () => ({
  getItemAsync: async (k: string) => (k === 'eyeball.connections' ? JSON.stringify([{ id: 'aaaa', project: 'my-app', conn: { host: 'my-box.example.ts.net', port: 7317, token: 't', secure: true, device: 'd' } }]) : null),
  setItemAsync: async () => {}, deleteItemAsync: async () => {},
}));
const mockLast: { tap: unknown } = { tap: null };
jest.mock('expo-notifications', () => ({
  setNotificationHandler: () => {}, getLastNotificationResponse: () => mockLast.tap, clearLastNotificationResponse: () => { mockLast.tap = null; },
  addNotificationResponseReceivedListener: () => ({ remove: () => {} }), addNotificationReceivedListener: () => ({ remove: () => {} }),
  getPermissionsAsync: async () => ({ granted: false }), requestPermissionsAsync: async () => ({ granted: false }),
}));

const net = { up: true, config: {} as object };
const PAGES = Object.fromEntries((['claude', 'file', 'device', 'terminal'] as const).map((p) => [p, repoScreen(p, () => <Text>{`the ${p} page`}</Text>)]));
let seen: string[] = [];
function Front() {
  const [, turn] = useState(0);
  useEffect(() => { const f = () => turn((n) => n + 1); mockNav.look.add(f); return () => { mockNav.look.delete(f); }; }, []);
  const Page = PAGES[mockNav.path.split(/[/?]/)[3]];
  return Page ? <Page /> : <Text>{`at ${mockNav.path}`}</Text>;
}
let tree: ReactTestRenderer;
let n = 0;
const words = () => { const w = JSON.stringify(tree.toJSON()); seen.push(w); return w; };
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
async function tap(kind: string) {
  mockLast.tap = { notification: { request: { identifier: `cold${(n += 1)}`, content: { data: { server: 'aaaa', kind } } } } };
  await act(async () => {
    tree = create(<ServersProvider><TerminalLockProvider><RepoStatusProvider><QueueProvider><NotificationTaps /><Front /></QueueProvider></RepoStatusProvider></TerminalLockProvider></ServersProvider>);
  });
}

beforeEach(() => {
  jest.useFakeTimers();
  seen = [];
  mockNav.path = '/';
  Object.assign(net, { up: true, config: { server_id: 'aaaa', project: 'my-app', role: 'owner' } });
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
  (globalThis as { fetch: unknown }).fetch = async (url: string) => {
    await new Promise((r) => { setTimeout(r, 50); });
    if (!net.up) throw new TypeError('network');
    const body = url.includes('/api/config') ? net.config : { tasks: [], counts: {}, items: [], unread: 0, devices: [], sessions: [] };
    const res = { ok: true, status: 200, url, headers: { get: () => null }, json: async () => body, clone: () => res };
    return res;
  };
});
afterEach(async () => { await act(async () => tree.unmount()); jest.useRealTimers(); });

it.each([['reply', 'claude'], ['permission', 'claude'], ['file', 'file'], ['device', 'device']])('%s: waits for the role of a repo of its own, then opens', async (kind, page) => {
  await tap(kind);
  expect(words()).toContain('Connecting…');
  await pass(200);
  expect(words()).toContain(`the ${page} page`);
});

it('a repo that is off says so; the item opens once it answers', async () => {
  net.up = false;
  await tap('reply');
  await pass(6000);
  expect(words()).toContain('Does not answer');
  net.up = true;
  await act(async () => { tree.root.findByProps({ title: 'Try again' }).props.onPress(); });
  await pass(500);
  expect(words()).toContain('the claude page');
});

it.each([{ server_id: 'aaaa', project: 'my-app', role: 'tester' }, { server_id: 'aaaa', project: 'my-app', role: 'probe' }, {}])('nobody but the owner sees it, not for a moment (%j)', async (config) => {
  net.config = config;
  await tap('reply');
  for (let i = 0; i < 20; i += 1) { words(); await pass(20); }
  expect(seen.join()).not.toContain('the claude page');
  expect(words()).toContain('at /repo/aaaa');
});
