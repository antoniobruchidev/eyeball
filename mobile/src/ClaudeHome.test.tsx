import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { InboxItem } from './api';
import { ClaudeHome } from './ClaudeHome';
import type { OpenRepo } from './RepoScreen';

const mockPush = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { router: { push: (...a: unknown[]) => mockPush(...a) }, useFocusEffect: (f: () => void) => useEffect(f, [f]) };
});
jest.mock('./useWatch', () => ({ useWatch: () => {} }));
jest.mock('./ServersContext', () => ({ useServers: () => ({ dismiss: jest.fn() }) }));
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ask: jest.fn(), sheet: null }) }));
const mockFlags = { terminal: true, voice: true };
jest.mock('./useClaudeVoice', () => ({ useTerminalFlags: () => mockFlags }));
jest.mock('./useReadAloud', () => ({ useReadAloud: () => ({ state: { phase: 'idle', reply: null }, dispatch: jest.fn(), play: async () => {}, read: jest.fn() }) }));
const mockStart = { start: jest.fn(), busy: false, error: null as string | null, onStarted: (_id: string) => {} };
jest.mock('./useStartClaude', () => ({ useStartClaude: (_r: unknown, _a: unknown, f: (id: string) => void) => { mockStart.onStarted = f; return mockStart; } }));
jest.mock('./ChatPage', () => ({ ChatPage: ({ session }: { session: string }) => `chat ${session}` }));

const s = (id: string, over = {}) => ({ id, agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null, ...over });
const item = (id: string, session_id: string, over: Partial<InboxItem> = {}): InboxItem => ({ id, kind: 'reply', session_id, created_at: '2026-12-23T12:00:00Z', first_line: `line of ${id}`, message: null, path: null, checkout: null, reason: null, is_dir: false, ...over });
const repo = (sessions: object[] | null, items: InboxItem[] = []) => ({ key: 'r', name: 'shop', conn: {}, status: { key: 'r', status: 'ok', items, sessions } }) as unknown as OpenRepo;
let tree: ReactTestRenderer;
const show = (r: OpenRepo, all = false) => act(async () => { tree = create(<ClaudeHome repo={r} all={all} />); });
const redraw = (r: OpenRepo) => act(async () => { tree.update(<ClaudeHome repo={r} all={false} />); });
const words = () => JSON.stringify(tree.toJSON());
const press = (label: string) => act(async () => { tree.root.findAll((x) => String(x.props.accessibilityLabel).startsWith(label) && x.props.onPress)[0].props.onPress(); });
beforeEach(() => { jest.clearAllMocks(); mockFlags.terminal = true; });
afterEach(() => act(() => tree.unmount()));

it('one chat opens at once, and stays when another starts or it ends', async () => {
  await show(repo([s('a')]));
  expect(words()).toContain('chat a');
  await redraw(repo([s('a'), s('b')]));
  expect(words()).toContain('chat a');
  await redraw(repo([]));
  expect(words()).toContain('chat a');
});
it('several are listed with what tells them apart', async () => {
  await show(repo([s('aaaa1'), s('bbbb1')], [item('r1', 'aaaa1'), item('p', 'bbbb1', { kind: 'permission', message: 'x' })]));
  expect(words()).toContain('line of r1');
  expect(words()).toContain('Asks you something');
  await press('Claude · bbbb');
  expect(mockPush).toHaveBeenCalledWith('/repo/r/claude/bbbb1');
});
it('none: starts Claude and goes to it', async () => {
  await show(repo([], [item('left', 'gone')]));
  expect(words()).toContain('Claude is not running in shop.');
  // What an ended terminal left can still be read.
  expect(words()).toContain('line of left');
  await press('Start Claude');
  expect(mockStart.start).toHaveBeenCalled();
  await act(async () => mockStart.onStarted('new'));
  expect(words()).toContain('chat new');
});
it('a repo without terminals says how to turn them on, and keeps what is there', async () => {
  mockFlags.terminal = false;
  await show(repo(null, [item('left', 'gone')]));
  expect(words()).toContain('start this repo with --terminal');
  expect(words()).toContain('line of left');
  expect(words()).not.toContain('"Start Claude"');
});
