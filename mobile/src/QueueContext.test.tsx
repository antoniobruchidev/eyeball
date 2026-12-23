import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import { QueueProvider, useQueue } from './QueueContext';
import type { Server } from './servers';

const conn = { host: 'my-box.example.ts.net', port: 7317, token: 't', secure: true, device: 'd' };
const mockServers = { ready: true, selected: { id: 'aaaa', project: 'My app', conn } as Server | null, report: jest.fn(), identify: jest.fn() };
const mockConfig = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
jest.mock('./api', () => ({
  ...jest.requireActual('./api'),
  listTasks: jest.fn(async () => ({ tasks: [], counts: {} })),
  getConfig: (...a: unknown[]) => mockConfig(...a),
}));

let queue: ReturnType<typeof useQueue>;
function Probe() { queue = useQueue(); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  mockConfig.mockReset();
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
  expect(queue.role).toBe('tester');
  // Once read, it is not asked for again.
  const asked = mockConfig.mock.calls.length;
  await pass(60_000);
  expect(mockConfig.mock.calls.length).toBe(asked);
});
