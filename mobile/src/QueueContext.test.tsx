import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import { checkField, readDraft, writeDraft } from './drafts';
import { QueueProvider, useQueue } from './QueueContext';
import type { Server } from './servers';

const conn = { host: 'my-box.example.ts.net', port: 7317, token: 't', secure: true, device: 'd' };
const mockServers = { ready: true, selected: { id: 'aaaa', project: 'My app', conn } as Server | null, report: jest.fn(), identify: jest.fn() };
const mockConfig = jest.fn();
const mockTasks = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
jest.mock('./api', () => ({
  ...jest.requireActual('./api'),
  listTasks: (...a: unknown[]) => mockTasks(...a),
  getConfig: (...a: unknown[]) => mockConfig(...a),
}));

let queue: ReturnType<typeof useQueue>;
function Probe() { queue = useQueue(); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  mockConfig.mockReset().mockResolvedValue({ server_id: 'aaaa', project: 'My app' });
  mockTasks.mockReset().mockResolvedValue({ tasks: [], counts: {} });
  mockServers.selected = { id: 'aaaa', project: 'My app', conn };
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(async () => { await act(async () => { tree.unmount(); }); jest.useRealTimers(); });

it('reads the config again while it fails, or the page would say Connecting for ever', async () => {
  const config = { server_id: 'aaaa', project: 'My app', role: 'tester' };
  mockConfig.mockRejectedValueOnce(new ApiError('unreachable', 'no')).mockRejectedValueOnce(new ApiError('server', 'no')).mockResolvedValue(config);
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  await pass(0);
  expect(mockServers.identify).not.toHaveBeenCalled();
  await pass(30_000);
  expect(mockServers.identify).toHaveBeenCalledWith(conn, config);
  // Once read, it is not asked for again.
  const asked = mockConfig.mock.calls.length;
  await pass(60_000);
  expect(mockConfig.mock.calls.length).toBe(asked);
});

it('a repo that does not answer is asked for its checks alone, and for its config as soon as it does', async () => {
  const no = new ApiError('unreachable', 'no');
  mockConfig.mockRejectedValue(no);
  mockTasks.mockRejectedValue(no);
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  await pass(60_000);
  expect(mockConfig).toHaveBeenCalledTimes(1);
  mockConfig.mockResolvedValue({ server_id: 'aaaa', project: 'My app' });
  mockTasks.mockResolvedValue({ tasks: [], counts: {} });
  await pass(5000);
  expect(mockServers.identify).toHaveBeenCalledTimes(1);
});

it('asks nothing in the background', async () => {
  let change = (_: string) => {};
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_t, f) => { change = f as never; return { remove: () => {} } as never; });
  mockConfig.mockRejectedValue(new ApiError('server', 'no'));
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  await pass(6000);
  act(() => change('background'));
  mockConfig.mockClear();
  await pass(60_000);
  expect(mockConfig).not.toHaveBeenCalled();
});

it('the checks of one repo are never shown for the next, not even for one render', async () => {
  mockTasks.mockResolvedValue({ tasks: [{ id: 5 }], counts: {} });
  const seen: string[] = [];
  const Look = () => { const q = useQueue(); seen.push(`${q.conn?.host} ${q.list?.tasks.length ?? '-'}`); return null; };
  await act(async () => { tree = create(<QueueProvider><Look /></QueueProvider>); });
  expect(seen.at(-1)).toBe('my-box.example.ts.net 1');
  mockTasks.mockReturnValue(new Promise(() => {}));
  mockServers.selected = { id: 'bbbb', project: 'other', conn: { ...conn, host: 'other' } };
  seen.length = 0;
  await act(async () => { tree.update(<QueueProvider><Look /></QueueProvider>); });
  expect(new Set(seen)).toEqual(new Set(['other -']));
});

it('a check that left the list takes its half-written note along', async () => {
  writeDraft('aaaa', checkField({ id: 5 }), 'half a note', '');
  mockTasks.mockResolvedValue({ tasks: [{ id: 5 }], counts: {} });
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  expect(readDraft('aaaa', checkField({ id: 5 }), '')).toBe('half a note');
  mockTasks.mockResolvedValue({ tasks: [], counts: {} });
  await pass(5000);
  expect(readDraft('aaaa', checkField({ id: 5 }), '')).toBe('');
});

it('a refresh during a poll asks once more after it, as the poll may be older than what was just done', async () => {
  const answers: ((v: unknown) => void)[] = [];
  mockTasks.mockImplementation(() => new Promise((r) => { answers.push(r); }));
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  let done = 0;
  void queue.refresh().then(() => { done += 1; });
  void queue.refresh().then(() => { done += 1; });
  // The poll itself does not queue up behind a slow answer.
  await pass(20_000);
  expect(answers).toHaveLength(1);
  await act(async () => answers[0]({ tasks: [{ id: 5 }], counts: {} }));
  expect([answers.length, done]).toEqual([2, 0]);
  await act(async () => answers[1]({ tasks: [], counts: {} }));
  expect([answers.length, done]).toEqual([2, 2]);
  expect(queue.list?.tasks).toEqual([]);
});

it('with a list on screen, one missing answer says nothing, and a second in a row does', async () => {
  await act(async () => { tree = create(<QueueProvider><Probe /></QueueProvider>); });
  await pass(0);
  mockTasks.mockRejectedValue(new ApiError('unreachable', "Can't reach my-box"));
  await pass(5000);
  expect(queue.error).toBeNull();
  await pass(5000);
  expect(queue.error).not.toBeNull();
  mockTasks.mockResolvedValue({ tasks: [], counts: {} });
  await pass(5000);
  expect(queue.error).toBeNull();
});
