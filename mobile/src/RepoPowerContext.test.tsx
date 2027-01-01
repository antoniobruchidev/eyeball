import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import { RepoPowerProvider } from './RepoPowerContext';
import { repoScreen } from './RepoScreen';
import RepoHome from '../app/repo/[key]/index';

const mockRouter = { canDismiss: () => true, dismissAll: jest.fn(), replace: jest.fn(), push: jest.fn() };
const mockS: { servers: Record<string, unknown>; front: boolean } = { servers: {}, front: true };
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    get router() { return mockRouter; }, Stack: { Screen: () => null }, useLocalSearchParams: () => ({ key: 'a' }),
    useFocusEffect: (f: () => void) => { const { front } = mockS; useEffect(() => (front ? f() : undefined), [f, front]); },
  };
});
jest.mock('./ServersContext', () => ({ useServers: () => mockS.servers }));
jest.mock('./QueueContext', () => ({ useQueue: () => ({ refresh: jest.fn() }) }));
jest.mock('./RepoStatusContext', () => ({
  useRepoStatus: () => ({ statuses: [{ key: 'a', name: 'my-app', status: 'ok', items: [], pending: 0, room: 0, sessions: [] }], watch: () => () => {} }),
}));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: { tokenFor: () => undefined, forget: () => {} } }) }));
const mockSheet = { ask: jest.fn(), close: jest.fn() };
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ...mockSheet, sheet: null }) }));
const mockAsk = jest.fn();
jest.mock('./askPerson', () => ({ askPerson: (q: unknown, o: { still: () => boolean }) => mockAsk(q, o.still) }));
const mockManager = { restartRepo: jest.fn(), stopRepo: jest.fn(), startRepo: jest.fn() };
jest.mock('./managerApi', () => ({
  restartRepo: (...a: unknown[]) => mockManager.restartRepo(...a), stopRepo: (...a: unknown[]) => mockManager.stopRepo(...a), startRepo: (...a: unknown[]) => mockManager.startRepo(...a),
}));
const mockSessions = jest.fn();
const mockChats = jest.fn();
jest.mock('./agentChatApi', () => ({ ...jest.requireActual('./agentChatApi'), listChats: () => mockChats() }));
jest.mock('./api', () => ({ ...jest.requireActual('./api'), listTerminalSessions: () => mockSessions(), getConfig: async () => ({ terminal: true }) }));

const conn = { host: 'h', port: 1, token: 't', secure: true };
const list = (state: string | null) => {
  const server = { id: 'a', project: 'my-app', conn, computer: 'm', slug: 'my-app', state, ...(state === 'running' ? {} : { off: true }) };
  mockS.servers = {
    ready: true, servers: state === null ? [] : [server], selected: server, roles: { a: 'owner' }, noRole: {}, devices: {},
    computers: state === null ? [] : [{ id: 'm', name: 'my-box', conn, status: 'ok', terminalLock: 'required', seenAt: 1, repos: [{ slug: 'my-app', name: 'my-app', state, log: [], remote: true }] }],
    select: jest.fn(), remove: jest.fn(), refresh: jest.fn(async () => {}),
  };
};
const Room = repoScreen('room', () => null);
let tree: ReactTestRenderer;
let Page: () => React.ReactNode = RepoHome;
const app = () => <RepoPowerProvider><Page /></RepoPowerProvider>;
const redraw = () => act(async () => { tree.update(app()); });
const says = (state: string | null) => { list(state); return redraw(); };
const words = () => JSON.stringify(tree.toJSON());
const button = (label: string) => tree.root.findAll((n) => n.props.label === label && n.props.onPress)[0];
const press = (label: string) => act(async () => { button(label).props.onPress(); });
const power = () => tree.root.findAll((n) => /^(Start|Stop|Restart) my-app$/.test(n.props.label) && n.props.onPress).map((n) => `${n.props.label.split(' ')[0]}${n.props.disabled ? ' off' : ''}${n.props.busy ? ' busy' : ''}`);
const later = () => { let settle!: { ok(v: unknown): void; no(e: unknown): void }; const p = new Promise((ok, no) => { settle = { ok, no }; }); return { p, ...settle }; };

beforeEach(async () => {
  jest.clearAllMocks();
  mockS.front = true;
  Page = RepoHome;
  mockAsk.mockReset().mockImplementation(async (_q, still) => still());
  mockSessions.mockResolvedValue([{ id: 's', exited: false }, { id: 'old', exited: true }]);
  mockChats.mockReset().mockResolvedValue([]);
  list('running');
  await act(async () => { tree = create(app()); });
});
afterEach(() => act(() => tree.unmount()));

it('a restart stays under way on every page while the list says stopped, and its error stays until dismissed', async () => {
  const answer = later();
  mockManager.restartRepo.mockReturnValue(answer.p);
  await press('Restart my-app');
  expect(mockAsk).toHaveBeenCalledTimes(1);
  expect(mockAsk.mock.calls[0][0].body).toMatch(/^Its open terminal ends/);
  expect(mockManager.restartRepo.mock.calls[0][2]).toBe(true);
  expect(power()).toEqual(['Restart off busy', 'Stop off']);
  await says('stopped');
  expect(power()).toEqual(['Restart off busy', 'Stop off']);
  expect(words()).toContain('Restarting…');
  expect(words()).not.toContain('Stopped');
  // Another page of the repo, opened meanwhile.
  Page = Room;
  await redraw();
  expect(power()).toEqual(['Restart off busy', 'Stop off']);
  await act(async () => answer.no(new ApiError('server', 'port in use')));
  expect(words()).toContain('port in use');
  expect(power()).toEqual(['Start']);
  Page = RepoHome;
  await says('running');
  expect(words()).toContain('port in use');
  await press('Close this message');
  expect(words()).not.toContain('port in use');
});

it('the next action takes the error away', async () => {
  mockManager.restartRepo.mockRejectedValue(new ApiError('server', 'port in use'));
  await press('Restart my-app');
  expect(words()).toContain('port in use');
  mockManager.stopRepo.mockReturnValue(new Promise(() => {}));
  await press('Stop my-app');
  expect(words()).not.toContain('port in use');
});

it('a repo that goes away takes its error with it, also one that comes too late', async () => {
  const answer = later();
  mockManager.restartRepo.mockReturnValue(answer.p);
  await press('Restart my-app');
  await says(null);
  await says('running');
  expect(power()).toEqual(['Restart', 'Stop']);
  await act(async () => answer.no(new ApiError('server', 'port in use')));
  expect(words()).not.toContain('port in use');
});

it('asks also when no terminal is open', async () => {
  mockSessions.mockResolvedValue([]);
  mockAsk.mockResolvedValue(false);
  await press('Stop my-app');
  expect(mockAsk.mock.calls[0][0].body).toMatch(/^No terminal or chat is open/);
  expect(mockManager.stopRepo).not.toHaveBeenCalled();
  expect(power()).toEqual(['Restart', 'Stop']);
});

it('counts the chats that run, and stops without a second question', async () => {
  mockChats.mockResolvedValue([{ id: 'c_1', status: 'working' }, { id: 'c_2', status: 'ended' }]);
  mockSessions.mockResolvedValue([{ id: 's', exited: false }, { id: 't', exited: false }]);
  mockManager.stopRepo.mockResolvedValue({ done: true });
  await press('Stop my-app');
  expect(mockAsk.mock.calls[0][0].body).toBe('1 chat and 2 open terminals end, and Claude if it runs in a terminal.');
  expect(mockAsk).toHaveBeenCalledTimes(1);
  expect(mockManager.stopRepo.mock.calls.map((c) => c[2])).toEqual([true]);
});

it('a chat alone is said, and chats that can not be read are not taken for none', async () => {
  mockSessions.mockResolvedValue([]);
  mockAsk.mockResolvedValue(false);
  mockChats.mockResolvedValue([{ id: 'c_1', status: 'idle' }]);
  await press('Stop my-app');
  expect(mockAsk.mock.calls[0][0].body).toBe('Its running chat ends.');
  mockChats.mockRejectedValue(new ApiError('unreachable', 'x'));
  await press('Stop my-app');
  expect(mockAsk.mock.calls[1][0].body).toMatch(/^It is not known/);
});

it('the question does not come up over another page', async () => {
  const count = later();
  mockSessions.mockReturnValue(count.p);
  await press('Stop my-app');
  mockS.front = false;
  await redraw();
  await act(async () => count.ok([]));
  // The question is only put if this still holds.
  expect(mockAsk.mock.calls[0][1]()).toBe(false);
  expect(mockManager.stopRepo).not.toHaveBeenCalled();
  mockS.front = true;
  await redraw();
  expect(power()).toEqual(['Restart', 'Stop']);
});

it('nor does the unlock sheet, and the page says that nothing was done', async () => {
  const locked = later();
  mockManager.stopRepo.mockReturnValue(locked.p);
  await press('Stop my-app');
  mockS.front = false;
  await redraw();
  expect(mockSheet.close).toHaveBeenCalled();
  await act(async () => locked.no(new ApiError('locked', 'locked')));
  expect(mockSheet.ask).not.toHaveBeenCalled();
  expect(words()).toMatch(/Nothing was done/);
});

it('a question that could not be put soon after the tap is a no', async () => {
  let change = (_: string) => {};
  const spy = jest.spyOn(AppState, 'addEventListener').mockImplementation((_t, f) => { change = f as never; return { remove: () => {} } as never; });
  const time = jest.spyOn(Date, 'now');
  const start = Date.parse('2026-12-23T12:00:00Z');
  const put = async (away: string | null, ms: number) => {
    time.mockReturnValue(start);
    const count = later();
    mockSessions.mockReturnValue(count.p);
    mockAsk.mockClear().mockImplementation(async (_q, still) => still());
    mockManager.stopRepo.mockReset().mockResolvedValue({ done: true });
    await press('Stop my-app');
    if (away) act(() => { change(away); change('active'); });
    time.mockReturnValue(start + ms);
    await act(async () => count.ok([]));
    expect(power()).toEqual(['Restart', 'Stop']);
    return mockManager.stopRepo.mock.calls.length;
  };
  expect(await put('background', 180_000)).toBe(0);
  expect(await put('background', 3000)).toBe(1);
  // Control Centre over the app is not away.
  expect(await put('inactive', 30_000)).toBe(1);
  // One who waited in front of a slow computer is asked all the same.
  expect(await put(null, 30_000)).toBe(1);
  spy.mockRestore();
  time.mockRestore();
});
