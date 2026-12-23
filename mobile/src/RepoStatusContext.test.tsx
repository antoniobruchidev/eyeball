import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { RepoStatusProvider, useRepoStatus } from './RepoStatusContext';
import type { Server } from './servers';

const conn = (host: string) => ({ host, port: 7317, token: 't', secure: true });
const mockServers = {
  servers: [{ id: 'a', project: 'a', conn: conn('a') }, { id: 'b', project: 'b', conn: conn('b') }, { id: 't', project: 't', conn: conn('t') },
    { id: 'off', project: 'off', conn: conn('off'), computer: 'm', slug: 'off', off: true }] as Server[],
  computers: [], summaries: {}, roles: { a: 'owner', b: 'owner', t: 'tester', off: 'owner' },
};
const mockList = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
jest.mock('./api', () => ({ ...jest.requireActual('./api'), listTerminalSessions: (c: { host: string }) => mockList(c.host) }));

const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
let state: ReturnType<typeof useRepoStatus>;
function Probe() { state = useRepoStatus(); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const asked = () => { const hosts = mockList.mock.calls.map((c) => c[0]); mockList.mockClear(); return hosts; };

beforeEach(async () => {
  jest.useFakeTimers();
  mockList.mockReset().mockResolvedValue([claude]);
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
  await act(async () => { tree = create(<RepoStatusProvider><Probe /></RepoStatusProvider>); });
});
afterEach(async () => { await act(async () => tree.unmount()); jest.useRealTimers(); });

it('asks for terminals only while a screen that shows them is in front, and only where this phone is the owner', async () => {
  await pass(20_000);
  expect(asked()).toEqual([]);
  let stop = () => {};
  act(() => { stop = state.watch(null); });
  await pass(0);
  expect(asked()).toEqual(['a', 'b']);
  expect(state.lines.working.map((l) => l.key)).toEqual(['a', 'b']);
  act(() => stop());
  await pass(20_000);
  expect(asked()).toEqual([]);
});

it('two screens at once ask once; a page asks its own repo only', async () => {
  const stops: (() => void)[] = [];
  act(() => { stops.push(state.watch(null), state.watch('a')); });
  await pass(0);
  mockList.mockClear();
  await pass(5000);
  expect(asked()).toEqual(['a', 'b']);
  act(() => stops[0]());
  await pass(0);
  mockList.mockClear();
  await pass(5000);
  expect(asked()).toEqual(['a']);
});

it('keeps what was known when a repo does not answer', async () => {
  act(() => { state.watch('a'); });
  await pass(0);
  mockList.mockRejectedValue(new Error('no'));
  await pass(5000);
  expect(state.statuses.find((s) => s.key === 'a')!.sessions).toEqual([claude]);
});
