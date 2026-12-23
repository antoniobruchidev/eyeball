import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';
import { Text } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { repoScreen } from './RepoScreen';
import type { RepoPage } from './serverRoutes';

const mockRouter = { canDismiss: () => true, dismissAll: jest.fn(), replace: jest.fn(), push: jest.fn() };
const mockState = { servers: {} as Record<string, unknown>, statuses: [] as unknown[] };
const mockRefresh = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    get router() { return mockRouter; }, Stack: { Screen: () => null },
    useLocalSearchParams: () => ({ key: 'a%40m1.my-app' }), useFocusEffect: (f: () => void) => useEffect(f, [f]),
  };
});
jest.mock('./ServersContext', () => ({ useServers: () => mockState.servers }));
jest.mock('./RepoStatusContext', () => ({ useRepoStatus: () => ({ statuses: mockState.statuses }) }));
jest.mock('./RepoState', () => ({ RepoOff: () => 'off' }));

const KEY = 'a@m1.my-app';
const server = { id: 'a', project: 'my-app', key: KEY, computer: 'm1', slug: 'my-app', state: 'running', conn: { host: 'h', port: 1, token: 't', secure: true } };
const state = (over: object = {}, status: string | undefined = 'ok') => {
  mockState.servers = { ready: true, servers: [server], computers: [], selected: server, roles: { [KEY]: 'owner' }, select: jest.fn(), refresh: mockRefresh, ...over };
  mockState.statuses = [{ key: KEY, status }];
};
let tree: ReactTestRenderer;
const open = (page: RepoPage | null) => {
  const Page = repoScreen(page, () => <Text>the page</Text>);
  act(() => { tree = create(<Page />); });
  return JSON.stringify(tree.toJSON());
};
beforeEach(() => { jest.clearAllMocks(); });
afterEach(() => act(() => tree.unmount()));

it('the owner sees the page', () => {
  state();
  expect(open('terminal')).toContain('the page');
});

it('a tester who follows a link to a page of the owner lands on the page of the repo', () => {
  state({ roles: { [KEY]: 'tester' } });
  expect(open('terminal')).not.toContain('the page');
  expect(mockRouter.replace.mock.calls).toEqual([['/repo/a%40m1.my-app']]);
  act(() => tree.unmount());
  expect(open('checks')).toContain('the page');
});

it('a repo that is gone leads back to the lists, once the phone has read what it knows', () => {
  state({ ready: false, servers: [] });
  open('room');
  expect(mockRouter.dismissAll).not.toHaveBeenCalled();
  act(() => tree.unmount());
  state({ servers: [] });
  open('room');
  expect(mockRouter.dismissAll).toHaveBeenCalledTimes(1);
});

it('while the role is on its way there is something to press', () => {
  state({ roles: {} });
  const shown = open('claude');
  expect(shown).toContain('Connecting…');
  act(() => { tree.root.findByProps({ title: 'Try again' }).props.onPress(); });
  expect(mockRefresh).toHaveBeenCalled();
});

it('one that does not run says so on every page', () => {
  state({ servers: [{ ...server, off: true }] });
  expect(open('files')).toContain('off');
});

it('the checks wait until the queue is of this repo, and select it', () => {
  const select = jest.fn();
  state({ selected: { ...server, key: 'other' }, select });
  expect(open('checks')).not.toContain('the page');
  expect(select).toHaveBeenCalledWith(KEY);
});

it('every page of a repo goes through the gate, under its own name', () => {
  const root = join(__dirname, '../app/repo/[key]');
  const files = readdirSync(root, { recursive: true, encoding: 'utf8' }).filter((f) => f.endsWith('.tsx')).sort();
  expect(files).toEqual(['check/[id].tsx', 'checks.tsx', 'claude/index.tsx', 'device.tsx', 'file.tsx', 'files.tsx', 'index.tsx', 'room.tsx', 'services.tsx', 'terminal.tsx']);
  for (const f of files) {
    const page = f === 'index.tsx' ? 'null' : `'${f.replace(/(\/.*)?(\.tsx)?$/, '')}'`;
    expect(readFileSync(join(root, f), 'utf8')).toContain(`export default repoScreen(${page}, `);
  }
});
