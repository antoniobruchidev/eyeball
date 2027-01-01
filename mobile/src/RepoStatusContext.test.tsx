import { AppState } from 'react-native';
import { ApiError } from './api';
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

const mockChats = jest.fn();
const mockQuestions = jest.fn();
jest.mock('./agentChatApi', () => ({
  ...jest.requireActual('./agentChatApi'), listChats: (c: { host: string }, token?: string) => mockChats(c.host, token),
  openQuestions: (c: { host: string }, ...rest: unknown[]) => mockQuestions(c.host, ...rest),
}));

// Reads that do not answer until the test is over: the lanes to a computer outlive it.
const held: ((v: unknown) => void)[] = [];
const never = () => new Promise<unknown>((resolve) => { held.push(resolve); });

const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
let state: ReturnType<typeof useRepoStatus>;
function Probe() { state = useRepoStatus(); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const asked = () => { const hosts = mockList.mock.calls.map((c) => c[0]); mockList.mockClear(); return hosts; };

beforeEach(async () => {
  jest.useFakeTimers();
  mockList.mockReset().mockResolvedValue([claude]);
  mockChats.mockReset().mockResolvedValue([]);
  mockQuestions.mockReset().mockResolvedValue([]);
  mockServers.summaries = {};
  mockServers.dismiss.mockClear();
  delete mockTokens.a;
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
  await act(async () => { tree = create(<RepoStatusProvider><Probe /></RepoStatusProvider>); });
});
afterEach(async () => {
  await act(async () => tree.unmount());
  await act(async () => { held.splice(0).forEach((resolve) => resolve([])); });
  jest.useRealTimers();
});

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
  it('a notice whose question was answered has no line, and the inbox is left to the computer', async () => {
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    mockChat.mockResolvedValue(page([]));
    await pass(30_000);
    expect(state.lines.asks).toEqual([]);
    expect(mockServers.dismiss).not.toHaveBeenCalled();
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

describe('the chats', () => {
  const T = '2027-01-01T10:00:00Z';
  const row = { id: 'c_1', agent: 'codex', agent_name: 'Codex', status: 'working', title: 'Fix it', reason: null, models: [], background: [], handoffs: [] };
  const notice = (id: string) => ({ id, kind: 'permission', session_id: 'c_1', created_at: T, first_line: '', message: 'Codex wants to use Bash', path: null, checkout: null, reason: null, is_dir: false });
  const question = { id: 'q1', title: 'rm', kind: 'permission' };
  const redraw = () => act(async () => { tree.update(<RepoStatusProvider><Probe /></RepoStatusProvider>); });
  const waits = async () => { mockServers.summaries = { a: { status: 'ok', items: [notice('p1'), notice('p2')], pending: 0, room: 0, seenAt: 1 } }; await redraw(); };
  const of = (key: string) => state.statuses.find((s) => s.key === key)!;
  beforeEach(() => { mockForget.mockClear(); mockChat.mockReset(); mockQuestions.mockResolvedValue([{ question, item: 'p2' }]); });

  it('are asked with the terminals and by the same watchers', async () => {
    await pass(20_000);
    expect(mockChats).not.toHaveBeenCalled();
    let stop = () => {};
    act(() => { stop = state.watch(null); });
    await pass(0);
    expect(mockChats.mock.calls).toEqual([['a', undefined], ['b', undefined]]);
    await pass(5000);
    expect(mockChats).toHaveBeenCalledTimes(4);
    act(() => stop());
    await pass(20_000);
    expect(mockChats).toHaveBeenCalledTimes(4);
  });
  it('neither of the two holds up the other when it fails, and what was known is kept', async () => {
    mockChats.mockResolvedValue([row]);
    mockList.mockRejectedValue(new Error('no'));
    act(() => { state.watch('a'); });
    await pass(0);
    expect([of('a').sessions, of('a').chats]).toEqual([null, [row]]);
    mockList.mockResolvedValue([claude]);
    mockChats.mockRejectedValue(new Error('no'));
    await pass(5000);
    expect([of('a').sessions, of('a').chats]).toEqual([[claude], [row]]);
    // One that never answers is not asked again, and the terminals still are.
    mockChats.mockImplementation(never);
    await pass(5000);
    mockChats.mockClear();
    mockList.mockClear();
    await pass(5000);
    expect([mockChats.mock.calls.length, mockList.mock.calls.length]).toEqual([0, 1]);
  });
  it('the unlock goes along, and with the lock the titles go from what was read', async () => {
    mockTokens.a = 'U';
    mockChats.mockResolvedValue([row]);
    act(() => { state.watch('a'); });
    await pass(0);
    expect(mockChats.mock.calls).toEqual([['a', 'U']]);
    expect(of('a').chats![0].title).toBe('Fix it');
    mockChats.mockImplementation(never);
    delete mockTokens.a;
    await redraw();
    expect(of('a').chats![0].title).toBeNull();
  });
  it('questions are read only with the unlock, and pair with their notices', async () => {
    act(() => { state.watch(null); });
    await waits();
    await pass(10_000);
    expect(mockQuestions).not.toHaveBeenCalled();
    expect(state.lines.asks.map((l) => [l.item, l.chat])).toEqual([['p1', null], ['p2', null]]);
    mockTokens.a = 'U';
    await redraw();
    await pass(0);
    expect(mockQuestions.mock.calls).toEqual([['a', 'c_1', 'U']]);
    expect(state.lines.asks.map((l) => [l.item, l.chat])).toEqual([['p1', null], ['p2', question]]);
    // A chat is not a terminal: its messages are not asked for.
    expect(mockChat).not.toHaveBeenCalled();
    delete mockTokens.a;
    await redraw();
    expect(state.lines.asks.map((l) => l.chat)).toEqual([null, null]);
  });
  it('a chat that has gone keeps plain lines, and is not asked again', async () => {
    mockTokens.a = 'U';
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    mockQuestions.mockRejectedValue(new ApiError('gone', 'There is no such chat.'));
    await pass(5000);
    expect(state.lines.asks.map((l) => l.chat)).toEqual([null, null]);
    mockQuestions.mockClear();
    await pass(20_000);
    expect(mockQuestions).not.toHaveBeenCalled();
  });
  it('an unlock that the computer no longer takes is forgotten', async () => {
    mockTokens.a = 'U';
    mockQuestions.mockRejectedValue(new ApiError('locked', 'The terminal is locked', 'locked'));
    act(() => { state.watch(null); });
    await waits();
    await pass(0);
    expect(mockForget).toHaveBeenCalledWith(conn('a'), 'U');
  });
});

describe('the lock and what the chats showed', () => {
  const row = { id: 'c_1', agent: 'codex', agent_name: 'Codex', status: 'asking', title: 'secret', reason: null, models: [], background: [], handoffs: [] };
  const notice = { id: 'p1', kind: 'permission', session_id: 'c_1', created_at: '', first_line: '', message: 'Codex wants to use Bash', path: null, checkout: null, reason: null, is_dir: false };
  const question = { id: 'q1', title: 'rm', kind: 'permission' };
  const redraw = () => act(async () => { tree.update(<RepoStatusProvider><Probe /></RepoStatusProvider>); });
  const inbox = async (items: object[]) => { mockServers.summaries = { a: { status: 'ok', items, pending: 0, room: 0, seenAt: 1 } }; await redraw(); };
  const token = async (t?: string) => { if (t) mockTokens.a = t; else delete mockTokens.a; await redraw(); await pass(0); };
  const shown = () => [state.statuses.find((s) => s.key === 'a')!.chats?.[0].title ?? null, state.lines.asks[0]?.chat ?? null];
  const later = () => { let resolve: (v: unknown) => void = () => {}; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
  const open = async () => {
    mockTokens.a = 'U';
    mockChats.mockResolvedValue([row]);
    mockQuestions.mockResolvedValue([{ question, item: 'p1' }]);
    act(() => { state.watch(null); });
    await inbox([notice]);
    await pass(0);
    expect(shown()).toEqual(['secret', question]);
    mockChats.mockImplementation(never);
    mockQuestions.mockImplementation(never);
  };

  it('is forgotten, not only hidden: the same unlock again shows nothing that was not read again', async () => {
    await open();
    await token();
    await token('U');
    expect(shown()).toEqual([null, null]);
  });
  it('an answer that arrives after the lock is dropped', async () => {
    const chats = later();
    const questions = later();
    mockChats.mockReturnValue(chats.promise);
    mockQuestions.mockReturnValue(questions.promise);
    mockTokens.a = 'U';
    act(() => { state.watch(null); });
    await inbox([notice]);
    await pass(0);
    mockChats.mockImplementation(never);
    mockQuestions.mockImplementation(never);
    await token();
    await act(async () => { chats.resolve([row]); questions.resolve([{ question, item: 'p1' }]); });
    await token('U');
    expect(shown()).toEqual([null, null]);
  });
  it('a question whose notice has gone is forgotten', async () => {
    await open();
    await inbox([]);
    await inbox([notice]);
    expect(shown()[1]).toBeNull();
  });
  it('the titles are asked for at once when the phone is unlocked, also past a read from before', async () => {
    mockChats.mockImplementation(never);
    act(() => { state.watch('a'); });
    await pass(1000);
    mockChats.mockReset().mockResolvedValue([row]);
    await token('U');
    expect(mockChats.mock.calls).toEqual([['a', 'U']]);
    expect(shown()[0]).toBe('secret');
    // The polling goes on as it was, and a lock asks nothing.
    await pass(3999);
    expect(mockChats).toHaveBeenCalledTimes(1);
    await pass(1);
    expect(mockChats).toHaveBeenCalledTimes(2);
    await token();
    expect(mockChats).toHaveBeenCalledTimes(2);
  });
});

it('says of a list that keeps failing that it does, until it is read again', async () => {
  const of = () => state.statuses.find((s) => s.key === 'a')!.failing ?? [];
  mockChats.mockRejectedValue(new Error('no'));
  act(() => { state.watch('a'); });
  await pass(0);
  await pass(5000);
  expect(of()).toEqual([]);
  await pass(5000);
  expect(of()).toEqual(['chats']);
  mockList.mockRejectedValue(new Error('no'));
  await pass(15_000);
  expect(of()).toEqual(['chats', 'terminals']);
  mockChats.mockResolvedValue([]);
  mockList.mockResolvedValue([claude]);
  await pass(5000);
  expect(of()).toEqual([]);
});
