import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { RepoStatusProvider, useRepoStatus } from './RepoStatusContext';
import type { Server } from './servers';

const conn = (host: string) => ({ host, port: 7317, token: 't', secure: true });
const mockServers = {
  servers: [{ id: 'a', project: 'a', conn: conn('a') }, { id: 'b', project: 'b', conn: conn('b') }, { id: 't', project: 't', conn: conn('t') },
    { id: 'off', project: 'off', conn: conn('off'), computer: 'm', slug: 'off', off: true }] as Server[],
  computers: [], summaries: {} as Record<string, unknown>, dismiss: jest.fn(), roles: { a: 'owner', b: 'owner', t: 'tester', off: 'owner' },
};
const mockList = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
const mockChat = jest.fn();
const mockTokens: Record<string, string | undefined> = {};
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: { tokenFor: (c: { host: string }) => mockTokens[c.host], forget: (...a: unknown[]) => mockForget(...a) } }) }));
const mockForget = jest.fn();
jest.mock('./api', () => ({
  ...jest.requireActual('./api'), listTerminalSessions: (c: { host: string }) => mockList(c.host),
  getChat: (c: { host: string }, ...rest: unknown[]) => mockChat(c.host, ...rest),
}));

const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
let state: ReturnType<typeof useRepoStatus>;
function Probe() { state = useRepoStatus(); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const asked = () => { const hosts = mockList.mock.calls.map((c) => c[0]); mockList.mockClear(); return hosts; };

beforeEach(async () => {
  jest.useFakeTimers();
  mockList.mockReset().mockResolvedValue([claude]);
  mockServers.summaries = {};
  mockServers.dismiss.mockClear();
  delete mockTokens.a;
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

describe('the questions of Claude', () => {
  const T = '2026-12-23T12:00:00Z';
  const notice = { id: 'p1', kind: 'permission', session_id: 's', created_at: T, first_line: '', message: 'Claude asks', path: null, checkout: null, reason: null, is_dir: false };
  const question = { id: 'q1', tool: 'Bash', input: null, cut: false, answerable: true, hidden: false, at: T };
  const page = (questions: object[]) => ({ chat: 'A', messages: [], state: 'working', complete: true, questions });
  const redraw = () => act(async () => { tree.update(<RepoStatusProvider><Probe /></RepoStatusProvider>); });
  const waits = async () => { mockServers.summaries = { a: { status: 'ok', items: [notice], pending: 0, room: 0, seenAt: 1 } }; await redraw(); };
  beforeEach(() => mockForget.mockClear());
  beforeEach(() => mockChat.mockReset().mockResolvedValue(page([question])));

  it('are read only where a notice waits and a list is in front, without the messages, as often as the inbox', async () => {
    act(() => { state.watch(null); });
    await pass(10_000);
    expect(mockChat).not.toHaveBeenCalled();
    await waits();
    await pass(0);
    expect(mockChat.mock.calls).toEqual([['a', 's', Number.MAX_SAFE_INTEGER, undefined]]);
    expect(state.lines.asks).toMatchObject([{ id: 'ask a q1', question }]);
    await pass(10_000);
    expect(mockChat).toHaveBeenCalledTimes(3);
  });
  it('not from the page of a repo, which reads its own', async () => {
    act(() => { state.watch('a'); });
    await waits();
    await pass(10_000);
    expect(mockChat).not.toHaveBeenCalled();
  });
  it('are read at once when the terminal was unlocked, and when asked to', async () => {
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    mockTokens.a = 'U';
    await redraw();
    await pass(0);
    expect(mockChat.mock.calls.at(-1)).toEqual(['a', 's', Number.MAX_SAFE_INTEGER, 'U']);
    mockChat.mockClear();
    await act(async () => state.readAsks());
    expect(mockChat).toHaveBeenCalledTimes(1);
  });
  it('an unlock that the computer no longer takes is forgotten, so that the card can ask for the next', async () => {
    mockTokens.a = 'U';
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    expect(mockForget).toHaveBeenCalledWith(conn('a'), 'U');
    mockForget.mockClear();
    mockChat.mockResolvedValue(page([{ ...question, input: { command: 'x' } }]));
    await pass(5000);
    expect(mockForget).not.toHaveBeenCalled();
  });
  it('the notice of an open question stays in the inbox, whatever was answered before it', async () => {
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    const second = { ...notice, id: 'p2', created_at: '2026-12-23T12:00:03Z' };
    mockChat.mockResolvedValue(page([{ ...question, id: 'q2', at: second.created_at, hidden: true }]));
    mockServers.summaries = { a: { status: 'ok', items: [notice, second], pending: 0, room: 0, seenAt: 1 } };
    await redraw();
    await pass(30_000);
    expect(mockServers.dismiss).not.toHaveBeenCalled();
  });
  it('a notice whose question was answered leaves the inbox', async () => {
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    mockChat.mockResolvedValue(page([]));
    await pass(5000);
    expect(state.lines.asks).toEqual([]);
    expect(mockServers.dismiss).not.toHaveBeenCalled();
    await pass(10_000);
    expect(mockServers.dismiss).toHaveBeenCalledWith('a', 'p1');
  });
  it('a question seen and answered in its open chat takes its notice along, once a list is in front', async () => {
    act(() => { state.watch('a'); state.sawAsks('a', 's', [question] as never, 1); state.sawAsks('a', 's', [], 2); });
    mockChat.mockResolvedValue(page([]));
    await waits();
    act(() => { state.watch(null); });
    await pass(10_000);
    expect(mockServers.dismiss).toHaveBeenCalledWith('a', 'p1');
  });
  it.each(['old', 'gone'])('a repo that can not say (%s) keeps the notice, and is not asked again', async (answer) => {
    mockChat.mockResolvedValue(answer);
    act(() => { state.watch(null); });
    await waits();
    await pass(20_000);
    expect(mockChat).toHaveBeenCalledTimes(1);
    expect(state.lines.asks).toMatchObject([{ id: 'ask a p1', question: null }]);
  });
});
