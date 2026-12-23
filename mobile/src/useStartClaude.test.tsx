import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { OpenRepo } from './RepoScreen';
import { useStartClaude } from './useStartClaude';

const shell = (id: string) => ({ id, agent: null, exited: false, foreground_agent: null, at_prompt: true, label: null, handoff: null });
const mockList = jest.fn();
let mockTickets = 0;
jest.mock('./api', () => ({
  ...jest.requireActual('./api'), listTerminalSessions: () => mockList(), openTerminalSession: async () => ({ id: 'new' }),
  terminalTicket: async (_c: unknown, session: string) => `${session}${(mockTickets += 1)}`,
}));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock }) }));
const mockLock = { tokenFor: () => 'U', forget: jest.fn() };

/** Every socket, in order, with what went into it. */
const sockets: { url: string; sent: string[]; closed: boolean }[] = [];
class Wire {
  readyState = 1; binaryType = ''; onopen: (() => void) | null = null; onmessage: ((e: { data: unknown }) => void) | null = null; onclose = null; onerror = null;
  private log = { url: '', sent: [] as string[], closed: false };
  constructor(url: string) {
    this.log.url = url.split('?')[1];
    sockets.push(this.log);
    setTimeout(() => { this.onopen?.(); if (url.includes('passive')) this.onmessage?.({ data: '{"size": {"cols": 200, "rows": 50}}' }); }, 10);
  }
  send(data: string | ArrayBuffer) { this.log.sent.push(typeof data === 'string' ? data : String.fromCharCode(...new Uint8Array(data))); }
  close() { this.log.closed = true; }
}
const real = global.WebSocket;
const onStarted = jest.fn();
let hook: ReturnType<typeof useStartClaude>;
const ask = async () => true;
function Probe() { hook = useStartClaude({ conn: { host: 'h', port: 1, token: 't' } } as OpenRepo, ask, onStarted); return null; }
let tree: ReactTestRenderer;
beforeEach(() => {
  jest.useFakeTimers();
  (global as { WebSocket: unknown }).WebSocket = Wire;
  sockets.length = 0; mockTickets = 0; onStarted.mockClear();
  act(() => { tree = create(<Probe />); });
});
afterEach(() => { act(() => tree.unmount()); global.WebSocket = real; jest.useRealTimers(); });
const start = (picked?: string) => act(async () => { void hook.start(picked); await jest.advanceTimersByTimeAsync(3000); });
const COMMAND = '\x05\x15claude --continue\r';

it('the terminal that was picked: joined in the size that it has, which is asked first', async () => {
  mockList.mockResolvedValue([shell('b')]);
  await start('b');
  expect(sockets).toEqual([
    { url: 'ticket=b1&passive=1', sent: [], closed: true },
    { url: 'ticket=b2', sent: ['{"resize":{"cols":200,"rows":50}}', COMMAND], closed: true },
  ]);
  expect(onStarted).toHaveBeenCalledWith('b');
});

it('a new terminal, though another waits at its prompt', async () => {
  mockList.mockResolvedValue([shell('b'), shell('new')]);
  await start();
  expect(sockets).toEqual([{ url: 'ticket=new1', sent: [COMMAND], closed: true }]);
  expect(onStarted).toHaveBeenCalledWith('new');
});
