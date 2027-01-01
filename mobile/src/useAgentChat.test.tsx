import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, terminalSocketHeaders } from './api';
import type { OpenRepo } from './RepoScreen';
import { useAgentChat } from './useAgentChat';

const mockTicket = jest.fn();
const mockEarlier = jest.fn();
const mockLock = { token: undefined as string | undefined, forget: jest.fn(), tokenFor: () => mockLock.token };
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock }) }));
jest.mock('./agentChatApi', () => ({
  ...jest.requireActual('./agentChatApi'),
  chatTicket: (_c: unknown, ...a: unknown[]) => mockTicket(...a),
  earlierItems: (_c: unknown, ...a: unknown[]) => mockEarlier(...a),
}));

class Wire {
  static all: Wire[] = [];
  /** Whether the computer's side is closed. */
  closed = false;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string, _p: undefined, readonly options: { headers: Record<string, string> }) { Wire.all.push(this); }
  /** As on Android: before the handshake is over there is no socket to close, and it opens all the same. */
  close() {
    if (this.readyState >= 2) return;
    if (this.readyState === 1) this.closed = true;
    this.readyState = 2;
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
}

const reply = (id: string) => ({ id, t: 'reply', text: `text of ${id}`, done: true });
const snapshot = (...ids: string[]) => ({ f: 'snapshot', state: { id: 'c_1' }, items: ids.map(reply), earlier: true });
const repo = { conn: { host: 'h', port: 1, token: 't' } } as OpenRepo;

const real = global.WebSocket;
const listeners = new Set<(state: string) => void>();
const app = (state: string) => act(async () => {
  Object.defineProperty(AppState, 'currentState', { value: state, configurable: true });
  for (const listener of [...listeners]) listener(state);
});

let got: ReturnType<typeof useAgentChat>;
function Probe({ id, of }: { id: string; of: OpenRepo }) { got = useAgentChat(of, id); return null; }
let tree: ReactTestRenderer | undefined;
const draw = (id = 'c_1', of = repo) => act(async () => {
  if (tree) tree.update(<Probe id={id} of={of} />); else tree = create(<Probe id={id} of={of} />);
});
const wire = () => Wire.all[Wire.all.length - 1];
const open = () => act(async () => wire().open());
const frame = (f: object) => act(async () => {
  if (wire().readyState === 0) wire().open();
  wire().onmessage?.({ data: JSON.stringify(f) });
});
const ids = () => got.view.items.map((item) => item.id);
/** What `loadEarlier` asks for, answered by hand. */
function pending() {
  let give!: (page: object) => void;
  let fail!: (e: unknown) => void;
  mockEarlier.mockReturnValueOnce(new Promise((resolve, reject) => { give = resolve; fail = reject; }));
  let done!: Promise<void>;
  act(() => { done = got.loadEarlier(); });
  const page = { items: [reply('r0')], earlier: false };
  return {
    answer: () => act(async () => { give(page); await done; }),
    refuse: (e: unknown) => act(async () => { fail(e); await done.catch(() => {}); }),
    done: () => done,
  };
}

beforeEach(() => {
  (global as { WebSocket: unknown }).WebSocket = Wire;
  Wire.all = [];
  mockTicket.mockReset().mockResolvedValue('tick');
  mockEarlier.mockReset();
  mockLock.forget.mockReset();
  mockLock.token = undefined;
  listeners.clear();
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_, listener) => {
    listeners.add(listener as (state: string) => void);
    return { remove: () => { listeners.delete(listener as (state: string) => void); } } as ReturnType<typeof AppState.addEventListener>;
  });
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(() => {
  act(() => tree?.unmount());
  tree = undefined;
  global.WebSocket = real;
  jest.restoreAllMocks();
});

it('follows the chat over a socket with the headers of the terminal', async () => {
  await draw();
  expect(got.phase).toBe('connecting');
  expect(mockTicket).toHaveBeenCalledWith('c_1', undefined);
  expect(wire().url).toBe('ws://h:1/api/chats/ws?ticket=tick');
  expect(wire().options.headers).toEqual(terminalSocketHeaders(repo.conn));
  await open();
  expect(wire().closed).toBe(false);
  await frame(snapshot('r1'));
  await frame({ f: 'piece', id: 'r1', text: ' more' });
  expect(got.phase).toBe('live');
  expect(got.view.items).toEqual([{ ...reply('r1'), text: 'text of r1 more' }]);
});

it('empties the view when the phone loses its unlock, and fills it again after the next one', async () => {
  mockLock.token = 'a';
  await draw();
  expect(mockTicket).toHaveBeenCalledWith('c_1', 'a');
  await frame(snapshot('r1'));
  const first = wire();
  mockLock.token = undefined;
  await draw();
  expect(got.view).toEqual({ state: null, items: [], earlier: false });
  expect(got.phase).toBe('locked');
  expect(first.closed).toBe(true);
  await act(async () => first.onmessage?.({ data: JSON.stringify(snapshot('r1')) }));
  expect(ids()).toEqual([]);
  mockLock.token = 'b';
  await draw();
  await frame(snapshot('r1'));
  expect(mockTicket).toHaveBeenLastCalledWith('c_1', 'b');
  expect(ids()).toEqual(['r1']);
});

it('an unlock that the computer ended is forgotten, and the view emptied', async () => {
  mockLock.token = 'a';
  await draw();
  await frame(snapshot('r1'));
  await act(async () => wire().onclose?.({ code: 4002 }));
  expect(ids()).toEqual([]);
  expect(got.phase).toBe('locked');
  expect(mockLock.forget.mock.calls).toEqual([[repo.conn, 'a']]);
});

it('without an unlock there is none to forget', async () => {
  mockTicket.mockRejectedValue(new ApiError('locked', 'locked', 'locked'));
  await draw();
  expect(got.phase).toBe('locked');
  expect(mockLock.forget).not.toHaveBeenCalled();
  mockLock.token = 'a';
  await draw();
  expect(mockLock.forget.mock.calls).toEqual([[repo.conn, 'a']]);
});

it('closes the socket in the background and opens one in front, keeping what was shown', async () => {
  await draw();
  await frame(snapshot('r1'));
  const first = wire();
  await app('inactive');
  expect(first.closed).toBe(false);
  await app('background');
  expect(first.closed).toBe(true);
  expect(got.phase).toBe('away');
  expect(ids()).toEqual(['r1']);
  await app('active');
  expect(Wire.all).toHaveLength(2);
  await frame(snapshot('r8', 'r9'));
  expect(ids()).toEqual(['r8', 'r9']);
});

it('opens nothing while it begins in the background', async () => {
  await app('background');
  await draw();
  expect(mockTicket).not.toHaveBeenCalled();
  await app('active');
  expect(Wire.all).toHaveLength(1);
});

it('another id starts empty', async () => {
  await draw();
  await frame(snapshot('r1'));
  const first = wire();
  await draw('c_2');
  expect(got.view.state).toBeNull();
  expect(ids()).toEqual([]);
  expect(got.phase).toBe('connecting');
  expect(first.closed).toBe(true);
  expect(mockTicket).toHaveBeenLastCalledWith('c_2', undefined);
});

it('stops with the page', async () => {
  await draw();
  await open();
  act(() => tree!.unmount());
  tree = undefined;
  expect(wire().closed).toBe(true);
  expect(listeners.size).toBe(0);
});

it.each<[string, () => Promise<void>]>([
  ['the page goes', async () => { act(() => tree!.unmount()); tree = undefined; }],
  ['the app goes to the background', () => app('background')],
])('closes a socket that opens after %s', async (_, leave) => {
  await draw();
  const first = wire();
  await leave();
  expect(first.closed).toBe(false);
  await act(async () => first.open());
  expect(first.closed).toBe(true);
});

it.each(['no_password', 'locked_out'] as const)('a refusal for %s keeps the unlock', async (reason) => {
  mockLock.token = 'a';
  mockTicket.mockRejectedValue(new ApiError('locked', reason, reason));
  await draw();
  expect(got.phase).toBe('locked');
  expect(mockLock.forget).not.toHaveBeenCalled();
});

it('the unlock of the next repo does not wake the chat of the one that was left', async () => {
  mockTicket.mockRejectedValueOnce(new ApiError('locked', 'locked', 'locked'));
  await draw();
  expect(got.phase).toBe('locked');
  mockLock.token = 'b';
  await draw('c_2', { conn: { host: 'h2', port: 1, token: 't' } } as OpenRepo);
  expect(mockTicket.mock.calls).toEqual([['c_1', undefined], ['c_2', 'b']]);
});

it('again connects at once', async () => {
  mockTicket.mockRejectedValueOnce(new ApiError('gone', 'no'));
  await draw();
  expect(got.phase).toBe('gone');
  await act(async () => got.again());
  expect(Wire.all).toHaveLength(1);
});

it('puts the earlier messages on top', async () => {
  mockLock.token = 'a';
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  expect(mockEarlier).toHaveBeenCalledWith('c_1', 'r1', 'a');
  await asked.answer();
  expect(ids()).toEqual(['r0', 'r1']);
  expect(got.view.earlier).toBe(false);
});

it('drops earlier messages that come for another chat', async () => {
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  await draw('c_2');
  await frame(snapshot('r1'));
  await asked.answer();
  expect(ids()).toEqual(['r1']);
});

it('drops earlier messages that were asked under an unlock that ended', async () => {
  mockLock.token = 'a';
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  mockLock.token = undefined;
  await draw();
  mockLock.token = 'b';
  await draw();
  await frame(snapshot('r1'));
  await asked.answer();
  expect(ids()).toEqual(['r1']);
});

it('drops earlier messages that no longer join the view', async () => {
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  await frame(snapshot('r5'));
  await asked.answer();
  expect(ids()).toEqual(['r5']);
});

it('a refused unlock is forgotten when earlier messages are asked for, and the caller hears of it', async () => {
  mockLock.token = 'a';
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  await asked.refuse(new ApiError('locked', 'locked', 'locked'));
  await expect(asked.done()).rejects.toThrow('locked');
  expect(mockLock.forget.mock.calls).toEqual([[repo.conn, 'a']]);
});

it('a failure for a chat that was left is not heard of', async () => {
  await draw();
  await frame(snapshot('r1'));
  const asked = pending();
  await draw('c_2');
  await asked.refuse(new ApiError('unreachable', 'no'));
  await expect(asked.done()).resolves.toBeUndefined();
});

it.each([
  ['no_password', 'no_password'], ['locked_out', 'locked_out'], ['locked', null],
] as const)('a ticket refused with %s says why no unlock would mend it', async (lockReason, refusal) => {
  mockTicket.mockRejectedValue(new ApiError('locked', 'x', lockReason));
  await draw();
  expect(got.phase).toBe('locked');
  expect(got.refusal).toBe(refusal);
});
