import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';
import { useState } from 'react';
import { Text, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { repoScreen } from './RepoScreen';
import type { RepoPage } from './serverRoutes';

const mockRouter = { canDismiss: () => true, dismissAll: jest.fn(), replace: jest.fn(), push: jest.fn() };
const mockState = { servers: {} as Record<string, unknown>, statuses: [] as unknown[], key: 'a%40m1.my-app' };
const mockRefresh = jest.fn();
const mockAskQueue = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    get router() { return mockRouter; }, Stack: { Screen: () => null },
    useLocalSearchParams: () => ({ key: mockState.key }), useFocusEffect: (f: () => void) => useEffect(f, [f]),
  };
});
jest.mock('./ServersContext', () => ({ useServers: () => mockState.servers }));
jest.mock('./RepoStatusContext', () => ({ useRepoStatus: () => ({ statuses: mockState.statuses }) }));
jest.mock('./QueueContext', () => ({ useQueue: () => ({ refresh: mockAskQueue }) }));
jest.mock('./RepoState', () => ({ RepoOff: () => 'off' }));

const KEY = 'a@m1.my-app';
const server = { id: 'a', project: 'my-app', key: KEY, computer: 'm1', slug: 'my-app', state: 'running', conn: { host: 'h', port: 1, token: 't', secure: true } };
const state = (over: object = {}, status: string | undefined = 'ok') => {
  mockState.servers = { ready: true, servers: [server], computers: [], selected: server, roles: { [KEY]: 'owner' }, noRole: {}, select: jest.fn(), refresh: mockRefresh, ...over };
  mockState.statuses = [{ key: KEY, status, seenAt: 0 }];
};
let tree: ReactTestRenderer;
const open = (page: RepoPage | null) => {
  const Page = repoScreen(page, () => <Text>the page</Text>);
  act(() => { tree = create(<Page />); });
  return JSON.stringify(tree.toJSON());
};
beforeEach(() => { jest.clearAllMocks(); mockState.key = 'a%40m1.my-app'; });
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
  // The selected repo is asked by the queue.
  expect(mockAskQueue).toHaveBeenCalled();
});

it.each([undefined, 'ok', 'offline'])('a repo of its own keeps the page a buzz opened until its role is known (%s)', (status) => {
  const single = { id: 'a', project: 'my-app', key: KEY, conn: server.conn };
  state({ servers: [single], selected: single, roles: {} }, status);
  mockState.statuses = [{ key: KEY, status, seenAt: 0 }];
  const Page = repoScreen('claude', () => <Text>the page</Text>);
  act(() => { tree = create(<Page />); });
  const words = () => JSON.stringify(tree.toJSON());
  expect(words()).toContain(status === 'offline' ? 'Does not answer' : 'Connecting…');
  expect(words()).not.toContain('the page');
  expect(mockRouter.replace).not.toHaveBeenCalled();
  state({ servers: [single], selected: single });
  act(() => tree.update(<Page />));
  expect(words()).toContain('the page');
  // The same with a tester's token: never the page, and only now away from it.
  act(() => tree.unmount());
  state({ servers: [single], selected: single, roles: {} }, status);
  act(() => { tree = create(<Page />); });
  state({ servers: [single], selected: single, roles: { [KEY]: 'tester' } });
  act(() => tree.update(<Page />));
  expect(words()).not.toContain('the page');
  expect(mockRouter.replace).toHaveBeenCalledTimes(1);
});

it('one too old to name a role is taken for a tester once its config was read', () => {
  state({ roles: {}, noRole: { [KEY]: true } });
  expect(open('claude')).not.toContain('the page');
  expect(mockRouter.replace).toHaveBeenCalledTimes(1);
});

it('what was typed for one repo never stands under the name of another', () => {
  const other = { ...server, id: 'b', key: 'b', project: 'other', slug: 'other' };
  state({ servers: [server, other], roles: { [KEY]: 'owner', b: 'owner' } });
  mockState.statuses.push({ key: 'b', status: 'ok' });
  const Page = repoScreen('room', ({ repo }) => {
    const [text, setText] = useState('');
    return <><Text>{repo.name}</Text><TextInput value={text} onChangeText={setText} /></>;
  });
  act(() => { tree = create(<Page />); });
  act(() => tree.root.findByType(TextInput).props.onChangeText('for my-app'));
  mockState.key = 'b';
  act(() => tree.update(<Page />));
  expect(JSON.stringify(tree.toJSON())).toContain('other');
  expect(tree.root.findByType(TextInput).props.value).toBe('');
});

it('the checks of another repo wait again, though the queue had caught up with the first', () => {
  const other = { ...server, id: 'b', key: 'b', project: 'other', slug: 'other' };
  state({ servers: [server, other], roles: { [KEY]: 'owner', b: 'owner' } });
  mockState.statuses.push({ key: 'b', status: 'ok' });
  const Page = repoScreen('checks', () => <Text>the page</Text>);
  act(() => { tree = create(<Page />); });
  expect(JSON.stringify(tree.toJSON())).toContain('the page');
  mockState.key = 'b';
  act(() => tree.update(<Page />));
  expect(JSON.stringify(tree.toJSON()) ?? '').not.toContain('the page');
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
  expect(files).toEqual(['chat/[id].tsx', 'check/[id].tsx', 'checks.tsx', 'claude/[session].tsx', 'claude/index.tsx', 'device.tsx', 'file.tsx', 'files.tsx', 'index.tsx', 'room.tsx', 'services.tsx', 'terminal.tsx']);
  for (const f of files) {
    const page = f === 'index.tsx' ? 'null' : `'${f.replace(/(\/.*)?(\.tsx)?$/, '')}'`;
    expect(readFileSync(join(root, f), 'utf8')).toContain(`export default repoScreen(${page}, `);
  }
});
