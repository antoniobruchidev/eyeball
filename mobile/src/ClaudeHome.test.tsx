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
jest.mock('./AgentChatPage', () => ({ AgentChatPage: ({ id }: { id: string }) => `agent ${id}` }));

const s = (id: string, over = {}) => ({ id, agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null, ...over });
const item = (id: string, session_id: string, over: Partial<InboxItem> = {}): InboxItem => ({ id, kind: 'reply', session_id, created_at: '2026-12-23T12:00:00Z', first_line: `line of ${id}`, message: null, path: null, checkout: null, reason: null, is_dir: false, ...over });
const repo = (sessions: object[] | null, items: InboxItem[] = [], chats: object[] | null = []) => ({ key: 'r', name: 'shop', conn: {}, status: { key: 'r', status: 'ok', items, sessions, chats } }) as unknown as OpenRepo;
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

const c = (id: string, over = {}) => ({ id, agent: 'codex', agent_name: 'Codex', title: 'Fix the queue', status: 'working', ...over });

it('with only a chat it opens that one, and does not say that Claude is not running', async () => {
  await show(repo([], [], [c('c_1')]));
  expect(words()).toContain('agent c_1');
  expect(words()).not.toContain('not running');
});
it('chats stand first, then terminals; an ended chat is not one', async () => {
  await show(repo([s('aaaa1')], [item('r1', 'c_1')], [c('c_1'), c('c_2', { title: null, status: 'asking', agent_name: 'Claude' }), c('c_3', { status: 'ended' })]));
  expect(words().indexOf('Fix the queue')).toBeLessThan(words().indexOf('Claude · aaaa'));
  expect(words()).toContain('New: line of r1');
  expect(words()).toContain('Asks you something');
  await press('Fix the queue');
  expect(mockPush).toHaveBeenCalledWith('/repo/r/chat/c_1');
});
it('one chat and one terminal are listed', async () => {
  await show(repo([s('a')], [], [c('c_1')]));
  expect(words()).toContain('Fix the queue');
  expect(words()).not.toContain('chat a');
});
it('notices of chats that have ended do not stand under the terminals', async () => {
  await show(repo([], [item('old', 'c_9'), item('left', 'gone')], [c('c_9', { status: 'ended' })]));
  const text = words();
  expect(text.indexOf('From chats that have ended')).toBeGreaterThan(-1);
  expect(text.indexOf('line of old')).toBeGreaterThan(text.indexOf('From chats that have ended'));
  expect(text.indexOf('line of left')).toBeGreaterThan(text.indexOf('From terminals that have ended'));
  expect(text.indexOf('line of left')).toBeLessThan(text.indexOf('From chats that have ended'));
});
it.each<[string, object[] | null, object[] | null, string]>([
  ['terminals', [s('aaaa1')], null, 'Claude · aaaa'], ['chats', null, [c('c_1')], 'Fix the queue'],
])('shows the %s although the other list is not read, and opens none by itself', async (_what, sessions, chats, shown) => {
  await show(repo(sessions, [], chats));
  expect(words()).toContain(shown);
  expect(words()).not.toContain('agent c_1');
  expect(words()).not.toContain('chat aaaa1');
});
it('with nothing known yet it loads, and does not say that nothing runs', async () => {
  await show(repo([], [], null));
  expect(words()).toContain('Loading…');
  expect(words()).not.toContain('not running');
});
it.each([['chats', 'The chats could not be read from the computer.'], ['terminals', 'The terminals could not be read from the computer.']])(
  'says that the %s can not be read', async (list, says) => {
    const r = repo(list === 'chats' ? [s('a')] : null, [item('left', 'gone')], list === 'chats' ? null : []);
    (r.status as { failing?: string[] }).failing = [list];
    await show(r);
    expect(words()).toContain(says);
    expect(words()).not.toContain('Loading…');
  });
it('a notice of no terminal does not stand as one of a terminal that ended', async () => {
  await show(repo([], [item('f', '', { session_id: null, kind: 'file', path: 'a.txt' }), item('left', 'gone')]));
  const text = words();
  expect(text.indexOf('Other notices')).toBeGreaterThan(text.indexOf('line of left'));
  expect(text.indexOf('a.txt')).toBeGreaterThan(text.indexOf('Other notices'));
});
it('a chat opened by a tap while a list was unread does not open again on the page below', async () => {
  await show(repo([s('aaaa1')], [], null));
  await press('Claude · aaaa');
  expect(mockPush).toHaveBeenCalledWith('/repo/r/claude/aaaa1');
  await redraw(repo([s('aaaa1')]));
  expect(words()).not.toContain('chat aaaa1');
  expect(words()).toContain('Claude · aaaa');
});
