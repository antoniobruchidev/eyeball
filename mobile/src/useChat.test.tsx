import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import type { OpenRepo } from './RepoScreen';
import { useChat } from './useChat';

const mockChat = jest.fn();
const mockLock = { token: undefined as string | undefined, forget: jest.fn(), tokenFor: () => mockLock.token };
const mockNav = { front: true };
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { useFocusEffect: (f: () => void) => useEffect(() => (mockNav.front ? f() : undefined), [f, mockNav.front]) };
});
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock }) }));
jest.mock('./api', () => ({ ...jest.requireActual('./api'), getChat: (_c: unknown, ...a: unknown[]) => mockChat(...a) }));

const msg = (id: string, seq: number, markdown: string) => ({ id, seq, who: 'claude', markdown, at: '2026-12-23T12:00:00Z', final: true, segments: [] });
const page = (messages: object[] = [], over = {}) => ({ chat: 'A', messages, state: 'idle', complete: true, questions: [], ...over });
const repo = { key: 'a', conn: { host: 'h', port: 1, token: 't' } } as OpenRepo;
let got: ReturnType<typeof useChat>;
function Probe({ session = 's' }: { session?: string }) { got = useChat(repo, session); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const draw = (session?: string) => act(async () => { if (tree) tree.update(<Probe session={session} />); else tree = create(<Probe session={session} />); });
const asked = () => { const n = mockChat.mock.calls.length; mockChat.mockClear(); return n; };

beforeEach(() => {
  jest.useFakeTimers();
  mockChat.mockReset().mockResolvedValue(page([msg('m', 3, 'Hello')]));
  mockLock.token = undefined;
  mockNav.front = true;
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(async () => { await act(async () => tree.unmount()); tree = undefined as never; jest.useRealTimers(); });

it('reads every second while in front, and asks for what is new only', async () => {
  await draw();
  await pass(3000);
  expect(mockChat.mock.calls.map((c) => c.slice(0, 2))).toEqual([['s', 0], ['s', 3], ['s', 3], ['s', 3]]);
  expect(got.chat!.messages).toHaveLength(1);
  mockNav.front = false;
  await draw();
  asked();
  await pass(10_000);
  expect(asked()).toBe(0);
});

it('one request at a time, and every five seconds after a failure', async () => {
  mockChat.mockReturnValue(new Promise(() => {}));
  await draw();
  await pass(4000);
  expect(asked()).toBe(1);
  await act(async () => tree.unmount());
  tree = undefined as never;
  mockChat.mockRejectedValue(new ApiError('unreachable', "Can't reach h"));
  await draw();
  await pass(4000);
  expect(asked()).toBe(1);
  expect(got.error).toBe("Can't reach h");
  mockChat.mockResolvedValue(page());
  await pass(1000);
  expect(got.error).toBeNull();
  await pass(2000);
  expect(asked()).toBe(3);
});

it('coming back while a request still runs does not start a second one', async () => {
  let first!: (p: unknown) => void;
  mockChat.mockReturnValueOnce(new Promise((r) => { first = r; }));
  await draw();
  mockNav.front = false;
  await draw();
  mockNav.front = true;
  await draw();
  await pass(3000);
  expect(mockChat).toHaveBeenCalledTimes(1);
  await act(async () => first(page([msg('m', 3, 'Hello')])));
  await pass(1000);
  expect(mockChat).toHaveBeenCalledTimes(2);
});

it('an answer for the terminal shown before does not show under this one', async () => {
  let late!: (p: unknown) => void;
  mockChat.mockReturnValueOnce(new Promise((r) => { late = r; }));
  await draw('one');
  mockChat.mockResolvedValue(page([msg('x', 1, 'of two')], { chat: 'B' }));
  await draw('two');
  await pass(0);
  await act(async () => late(page([msg('y', 9, 'of one')])));
  expect(got.chat!.messages.map((m) => m.markdown)).toEqual(['of two']);
});

it('reads again at once after the unlock, with it', async () => {
  await draw();
  await pass(100);
  asked();
  mockLock.token = 'U';
  await draw();
  await pass(0);
  expect(mockChat.mock.calls[0]).toEqual(['s', 3, 'U']);
});

it('an unlock that the computer no longer takes is forgotten', async () => {
  mockLock.token = 'U';
  mockChat.mockResolvedValue(page([], { questions: [{ id: 'q', input: null }] }));
  await draw();
  await pass(0);
  expect(mockLock.forget).toHaveBeenCalledWith(repo.conn, 'U');
});

it.each(['gone', 'old'])('%s ends the reading and keeps what was there', async (answer) => {
  await draw();
  await pass(0);
  mockChat.mockResolvedValue(answer);
  await pass(1000);
  expect(got.end).toBe(answer);
  expect(got.chat!.messages).toHaveLength(1);
  asked();
  await pass(10_000);
  expect(asked()).toBe(0);
});
