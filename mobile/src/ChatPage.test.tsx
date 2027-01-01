import { AppState, FlatList, StyleSheet, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, type InboxItem } from './api';
import { ChatPage } from './ChatPage';
import { forgetDrafts } from './drafts';
import type { OpenRepo } from './RepoScreen';

const mockApi = { chat: jest.fn(), text: jest.fn(), answer: jest.fn(), item: jest.fn() };
jest.mock('./api', () => ({
  ...jest.requireActual('./api'), getChat: (_c: unknown, ...a: unknown[]) => mockApi.chat(...a), sendText: (_c: unknown, ...a: unknown[]) => mockApi.text(...a),
  answerQuestion: (_c: unknown, ...a: unknown[]) => mockApi.answer(...a), getInboxItem: (_c: unknown, ...a: unknown[]) => mockApi.item(...a),
}));
const mockLock = { token: 'U' as string | undefined, tokenFor: () => mockLock.token, forget: jest.fn() };
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock, needsUnlock: () => mockLock.token === undefined }) }));
const mockPush = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { router: { push: (...a: unknown[]) => mockPush(...a) }, useFocusEffect: (f: () => void) => useEffect(f, [f]) };
});
const mockDismiss = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => ({ dismiss: mockDismiss }) }));
jest.mock('./RepoStatusContext', () => ({ useRepoStatus: () => ({ sawAsks: mockSaw, lines: mockLines }) }));
const mockSaw = jest.fn();
const mockLines = { asks: [] as object[] };
const mockVoice = { state: { kind: 'idle' }, record: jest.fn() };
const mockUnlock = jest.fn();
const mockFlags = { terminal: true, voice: true };
jest.mock('./useClaudeVoice', () => ({
  useTerminalFlags: () => mockFlags, useClaudeVoice: () => ({ voice: mockVoice, sheet: null, locked: mockLock.token === undefined, unlock: mockUnlock, ask: jest.fn() }),
}));
const mockRead = { state: { phase: 'idle', reply: null }, dispatch: jest.fn(), play: jest.fn(async () => {}), read: jest.fn() };
jest.mock('./useReadAloud', () => ({ useReadAloud: () => mockRead }));
jest.mock('./useStartClaude', () => ({ useStartClaude: () => ({ start: mockStart, busy: false, error: null }) }));
const mockStart = jest.fn();
jest.mock('expo-keep-awake', () => ({ activateKeepAwakeAsync: async () => {}, deactivateKeepAwake: async () => {} }));
jest.mock('./ClaudeBeforeChat', () => ({ ClaudeBeforeChat: () => 'before' }));

const T = Date.parse('2026-12-23T12:00:00Z');
const at = (s: number) => new Date(T + s * 1000).toISOString();
const msg = (id: string, seq: number, markdown: string, over = {}) => ({ id, seq, who: 'claude', markdown, at: at(seq), final: true, segments: [{ kind: 'speak', text: markdown }], ...over });
const question = (id: string, over = {}) => ({ id, tool: 'Bash', input: { command: `run ${id}` }, cut: false, answerable: true, hidden: false, at: at(0), ...over });
const page = (over = {}) => ({ chat: 'A', messages: [msg('m1', 1, 'Hello')], state: 'idle', complete: true, questions: [], ...over });
const item = (id: string, over: Partial<InboxItem> = {}): InboxItem => ({ id, kind: 'reply', session_id: 's', created_at: at(3), first_line: 'Hello', message: null, path: null, checkout: null, reason: null, is_dir: false, ...over });
const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
const repo = (items: InboxItem[] = [], sessions: object[] = [claude], row: object | null = null) => ({
  key: 'r', name: 'shop', conn: { host: 'h', port: 1, token: 't' }, computer: row ? { name: 'studio' } : null, row, status: { key: 'r', status: 'ok', items, sessions },
}) as unknown as OpenRepo;

let tree: ReactTestRenderer;
let shown: OpenRepo;
const el = (r: OpenRepo, wanted?: string) => { shown = r; return <ChatPage key="s" repo={r} session="s" item={wanted} onStarted={() => {}} />; };
const show = (r = repo(), wanted?: string) => act(async () => { tree = create(el(r, wanted)); });
const redraw = (r = shown) => act(async () => { tree.update(el(r)); });
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
type Node = ReturnType<ReactTestRenderer['toJSON']> | string;
const textOf = (n: Node | Node[]): string => (typeof n === 'string' ? n : Array.isArray(n) ? n.map(textOf).join('\n') : n ? textOf((n.children ?? []) as Node[]) : '');
const words = () => textOf(tree.toJSON());
const button = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress)[0];
const press = (label: string) => act(async () => { button(label).props.onPressIn?.(); button(label).props.onPress(); });
const field = () => tree.root.findAllByType(TextInput).find((x) => x.props.accessibilityLabel === 'Write to Claude')!.props;
const type = (text: string) => act(() => field().onChangeText(text));

beforeEach(() => {
  jest.useFakeTimers({ now: T + 60_000 });
  jest.clearAllMocks();
  mockLock.token = 'U';
  mockVoice.state = { kind: 'idle' };
  mockLines.asks = [];
  mockApi.chat.mockReset().mockResolvedValue(page());
  mockApi.text.mockReset().mockResolvedValue(undefined);
  mockApi.answer.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(async () => { await act(async () => tree.unmount()); forgetDrafts('r'); jest.useRealTimers(); });

it('shows the messages and what Claude is doing', async () => {
  mockApi.chat.mockResolvedValue(page({ state: 'working', messages: [msg('m1', 1, 'Hello'), msg('u', 2, 'do it', { who: 'owner' })] }));
  await show();
  expect(words()).toContain('Hello');
  expect(words()).toContain('do it');
  expect(words()).toContain('Claude is working');
  await press('Listen');
  expect(mockRead.read).toHaveBeenCalledWith(expect.objectContaining({ id: 'm1', markdown: 'Hello' }));
});

it('a typed message shows once: on its way, then as the computer has it', async () => {
  await show();
  type('do it');
  await press('Send');
  expect(mockApi.text.mock.calls).toEqual([['s', 'do it', 'U']]);
  expect(field().value).toBe('');
  expect(words().match(/do it/g)).toHaveLength(1);
  mockApi.chat.mockResolvedValue(page({ messages: [msg('u', 2, 'do it', { who: 'owner' })] }));
  await pass(1000);
  expect(words().match(/do it/g)).toHaveLength(1);
  expect(words()).not.toContain('Sending');
});

it('not sent: the text is in the field again, with the reason and the way out', async () => {
  mockApi.text.mockRejectedValue(Object.assign(new ApiError('server', 'x'), { reason: 'not_foreground' }));
  await show();
  type('do it');
  await press('Send');
  expect(field().value).toBe('do it');
  expect(words()).toContain('Not sent: Claude is not in front in its terminal.');
  await press('Open the terminal');
  expect(mockPush).toHaveBeenCalledWith('/repo/r/terminal?session=s');
});

it('locked: asks for the unlock, and nothing goes by itself afterwards', async () => {
  mockLock.token = undefined;
  await show();
  type('do it');
  expect(button('Send')).toBeUndefined();
  await press('Unlock');
  expect(mockUnlock).toHaveBeenCalled();
  mockLock.token = 'U';
  await redraw();
  await pass(5000);
  expect(mockApi.text).not.toHaveBeenCalled();
  expect(field().value).toBe('do it');
});

it('a refused unlock is forgotten', async () => {
  mockApi.text.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
  await show();
  type('do it');
  await press('Send');
  expect(mockLock.forget).toHaveBeenCalledWith(shown.conn, 'U');
  expect(field().value).toBe('do it');
});

describe('while Claude asks', () => {
  it('nothing can be written or said, and the cards stand there, the oldest first', async () => {
    mockApi.chat.mockResolvedValue(page({ questions: [question('q2', { at: at(9) }), question('q1', { at: at(5) })] }));
    await show();
    expect(field().editable).toBe(false);
    expect(button('Send').props.disabled).toBe(true);
    expect(button('Speak to Claude').props.disabled).toBe(true);
    expect(words()).toContain('Answer Claude’s question first. It is just above.');
    expect(words().indexOf('run q1')).toBeLessThan(words().indexOf('run q2'));
    expect(words().indexOf('run q1')).toBeGreaterThan(0);
  });
  it('one that was put away is one quiet line, with the way to the terminal', async () => {
    mockApi.chat.mockResolvedValue(page({ questions: [question('q1', { hidden: true })] }));
    await show();
    expect(words()).not.toContain('run q1');
    expect(words()).toContain('It waits in the terminal.');
    await press('Open the terminal');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/terminal?session=s');
  });
  it('after an answer the page asks at once what is so', async () => {
    mockApi.chat.mockResolvedValue(page({ questions: [question('q3')] }));
    await show();
    await pass(600);
    mockApi.chat.mockClear();
    mockApi.chat.mockResolvedValue(page());
    await press('Deny');
    expect(mockApi.answer.mock.calls).toEqual([['s', 'q3', { allow: false }, 'U']]);
    expect(mockApi.chat).toHaveBeenCalledTimes(1);
    expect(words()).not.toContain('run q3');
    expect(field().editable).toBe(true);
  });
});

describe('the inbox in the chat', () => {
  const see = (keys: string[]) => act(async () => {
    const list = tree.root.findByType(FlatList).props;
    list.onViewableItemsChanged({ viewableItems: list.data.filter((e: { id: string }) => keys.includes(e.id)).map((e: { id: string }) => ({ item: e, isViewable: true })) });
  });
  it('a reply is read once its message was on the screen', async () => {
    await show(repo([item('r1')]));
    expect(mockDismiss).not.toHaveBeenCalled();
    await see(['m1']);
    expect(mockDismiss.mock.calls).toEqual([['r', 'r1']]);
  });
  it('not while the app is away', async () => {
    await show(repo([item('r1')]));
    Object.defineProperty(AppState, 'currentState', { value: 'background', configurable: true });
    await see(['m1']);
    expect(mockDismiss).not.toHaveBeenCalled();
  });
  it('one that is not in the chat can be read whole, and stays while the page is open', async () => {
    mockApi.chat.mockResolvedValue(page({ messages: [], complete: false }));
    mockApi.item.mockResolvedValue({ ...item('r1'), markdown: 'Hello\n\nthe rest', segments: [] });
    await show(repo([item('r1')]));
    await see(['r1']);
    expect(mockDismiss).not.toHaveBeenCalled();
    expect(words()).toContain('Only finished replies show here.');
    await press('Read');
    expect(words()).toContain('the rest');
    expect(mockDismiss).toHaveBeenCalledWith('r', 'r1');
    await redraw(repo([]));
    expect(words()).toContain('the rest');
  });
  it('a file is a line that opens it', async () => {
    await show(repo([item('f', { kind: 'file', path: 'docs/a.md', first_line: 'docs/a.md' })]));
    await press('Open');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/file?item=f');
  });
  it('what waits in other terminals is one tap away', async () => {
    await show(repo([item('x', { session_id: 'gone' })]));
    await press('1 more from other terminals');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/claude?all=1');
  });
});

it('an Eyeball without the chat keeps the page it had', async () => {
  mockApi.chat.mockResolvedValue('old');
  await show();
  expect(words()).toContain('before');
});

it('a terminal that ended says so, keeps its messages, and offers to start Claude', async () => {
  await show();
  mockApi.chat.mockResolvedValue('gone');
  await pass(1000);
  expect(words()).toContain('This terminal has ended.');
  expect(words()).toContain('Hello');
  expect(tree.root.findAllByType(TextInput)).toEqual([]);
  await press('Start Claude');
  expect(mockStart).toHaveBeenCalled();
});

describe('a notice of a question that the computer did not list', () => {
  const line = (over = {}) => ({ id: 'ask r p', key: 'r', session: 's', item: 'p', question: null, detail: 'Claude needs your permission to use Bash', title: 'Claude in shop asks', ...over });
  it('is a card that leads to the terminal, and holds nothing back: the computer says if it may be sent', async () => {
    mockApi.chat.mockResolvedValue(page({ messages: [], complete: false }));
    mockLines.asks = [line()];
    await show(repo([item('p', { kind: 'permission' })], [claude], { hooks: 'old' }));
    expect(words()).toContain('Claude needs your permission to use Bash');
    expect(field().editable).toBe(true);
    expect(button('Speak to Claude').props.disabled).toBe(false);
    expect(words()).not.toContain('Answer Claude’s question first');
    expect(tree.root.findAll((x) => x.props.title === 'Open the terminal')).toHaveLength(1);
    await press('Open the terminal');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/terminal?session=s');
    await press('Dismiss');
    expect(mockDismiss.mock.calls).toEqual([['r', 'p']]);
  });
  it('of another terminal, another repo or a listed question is none of this chat', async () => {
    mockLines.asks = [line({ session: 'x' }), line({ key: 'z' }), line({ question: question('q') })];
    await show();
    expect(field().editable).toBe(true);
    expect(words()).not.toContain('needs your permission');
  });
});

it('Claude has left the terminal: a new one is opened, or this one if it is picked', async () => {
  await show(repo([], [{ ...claude, agent: null, foreground_agent: null, at_prompt: true }]));
  expect(words()).toContain('Claude is not running in this terminal.');
  await press('Start Claude');
  expect(mockStart).toHaveBeenLastCalledWith();
  await press('Start it in this terminal');
  expect(mockStart).toHaveBeenLastCalledWith('s');
  await redraw(repo([], [{ ...claude, agent: null, foreground_agent: null, at_prompt: false }]));
  expect(button('Start it in this terminal')).toBeUndefined();
});

it('old hooks: says what is missing and what to do about it', async () => {
  mockApi.chat.mockResolvedValue(page({ messages: [], complete: false }));
  await show(repo([], [claude], { hooks: 'old' }));
  expect(words()).toContain('Only finished replies show here. On the repo manager’s page of studio press Update for the phone chat, then start Claude again.');
});

describe('the place in the list', () => {
  const list = () => tree.root.findByType(FlatList).props;
  const scroll = (y: number) => act(() => list().onScroll({ nativeEvent: { contentOffset: { y }, layoutMeasurement: { height: 500 }, contentSize: { height: 2000 } } }));
  it('says that something new came while the reader is further up, and only then', async () => {
    await show();
    act(() => list().onContentSizeChange(300, 2000));
    // Where the page's own scrolling passes is not the reader's doing.
    scroll(200);
    mockApi.chat.mockResolvedValue(page({ messages: [msg('m1b', 2, 'Then')] }));
    await pass(1000);
    expect(button('New messages')).toBeUndefined();
    scroll(1500);
    scroll(200);
    expect(button('New messages')).toBeUndefined();
    mockApi.chat.mockResolvedValue(page({ messages: [msg('m2', 3, 'More')] }));
    await pass(1000);
    await press('New messages');
    expect(button('New messages')).toBeUndefined();
  });
});

test('with little room, as with the keyboard open, the cards give way and not the field below them', async () => {
  mockApi.chat.mockResolvedValue(page({ questions: [question('q1')] }));
  await show();
  const dock = tree.root.findAll((x) => x.props.testID === 'dock')[0];
  expect(StyleSheet.flatten(dock.props.style).flexShrink).toBe(1);
});

it.each([['t2', '1 more from other terminals'], ['c_1', '1 more from other chats and terminals']])('what waits in %s is counted as what it is', async (session, label) => {
  await show(repo([item('i', { session_id: session })]));
  expect(words()).toContain(label);
});

it('a drag between two quick changes of height is the reader leaving the end', async () => {
  const end = jest.spyOn(FlatList.prototype, 'scrollToEnd').mockImplementation(() => {});
  await show();
  const list = () => tree.root.findByType(FlatList).props;
  const at = (offset: number, content: number) => ({ nativeEvent: { contentOffset: { y: offset }, layoutMeasurement: { height: 500 }, contentSize: { height: content } } });
  act(() => { list().onLayout({ nativeEvent: { layout: { height: 500 } } }); list().onContentSizeChange(300, 2000); });
  await pass(50);
  act(() => { list().onScrollBeginDrag(at(1500, 2000)); list().onScroll(at(600, 2000)); });
  end.mockClear();
  act(() => { list().onContentSizeChange(300, 2100); });
  act(() => { list().onScrollEndDrag(at(600, 2100)); });
  await pass(1000);
  act(() => { list().onContentSizeChange(300, 2200); });
  await pass(1000);
  expect(end).not.toHaveBeenCalled();
  end.mockRestore();
});
