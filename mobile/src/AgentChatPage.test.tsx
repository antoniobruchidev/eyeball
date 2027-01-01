import { AppState, FlatList, ScrollView, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { AgentChatPage } from './AgentChatPage';
import type { ChatItem, ChatState } from './agentChatApi';
import { ApiError, type InboxItem } from './api';
import type { ChatViewState } from './chatView';
import { forgetDrafts } from './drafts';
import type { OpenRepo } from './RepoScreen';

const mockApi = { send: jest.fn(), take: jest.fn(), stop: jest.fn(), spoken: jest.fn(), answer: jest.fn() };
jest.mock('./agentChatApi', () => ({
  ...jest.requireActual('./agentChatApi'), sendMessage: (_c: unknown, ...a: unknown[]) => mockApi.send(...a), takeBack: (_c: unknown, ...a: unknown[]) => mockApi.take(...a),
  stopChat: (_c: unknown, ...a: unknown[]) => mockApi.stop(...a), spokenReply: (_c: unknown, ...a: unknown[]) => mockApi.spoken(...a),
  answerChat: (_c: unknown, ...a: unknown[]) => mockApi.answer(...a),
}));
const mockChat = { view: { state: null, items: [], earlier: false } as ChatViewState, phase: 'live', refusal: null as string | null, loadEarlier: jest.fn(), again: jest.fn() };
jest.mock('./useAgentChat', () => ({ useAgentChat: () => ({ ...mockChat }) }));
const mockLock = { token: 'U' as string | undefined, tokenFor: () => mockLock.token, forget: jest.fn() };
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock, needsUnlock: () => mockLock.token === undefined }) }));
const mockPush = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { router: { push: (...a: unknown[]) => mockPush(...a) }, useFocusEffect: (f: () => void) => useEffect(f, [f]) };
});
const mockDismiss = jest.fn();
jest.mock('./ServersContext', () => ({ useServers: () => ({ dismiss: mockDismiss }) }));
const mockVoice = { state: { kind: 'idle' } as Record<string, unknown>, record: jest.fn(), send: jest.fn(), discard: jest.fn(), replay: jest.fn(), stop: jest.fn(), replaying: false };
const mockUnlock = jest.fn();
const mockFlags = { terminal: true, voice: true };
jest.mock('./useClaudeVoice', () => ({
  useTerminalFlags: () => mockFlags, useClaudeVoice: () => ({ voice: mockVoice, sheet: null, locked: mockLock.token === undefined, unlock: mockUnlock, ask: jest.fn() }),
}));
const mockRead = { state: { phase: 'idle', reply: null }, dispatch: jest.fn(), play: jest.fn(async () => {}), read: jest.fn(), readFrom: async (load: () => Promise<unknown>) => { mockRead.read(await load()); } };
jest.mock('./useReadAloud', () => ({ useReadAloud: () => mockRead }));
jest.mock('expo-keep-awake', () => ({ activateKeepAwakeAsync: async () => {}, deactivateKeepAwake: async () => {} }));
const mockCopy = jest.fn(async (_: string) => {});
jest.mock('expo-clipboard', () => ({ setStringAsync: (t: string) => mockCopy(t) }));
const mockDrawn: string[] = [];
jest.mock('./Markdown', () => {
  const { Markdown } = jest.requireActual('./Markdown');
  return { Markdown: (p: { text: string }) => { mockDrawn.push(p.text); return Markdown(p); } };
});

const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'codex', agent_name: 'Codex', session_id: 'x', title: 'Fix it', branch: null, status: 'idle', mode: null, modes: [], model: null, models: [],
  commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
});
const reply = (id: string, text = `text of ${id}`, done = true): ChatItem => ({ id, t: 'reply', text, done });
const action = (id: string, over = {}): ChatItem => ({ id, t: 'action', tool: 'Bash', input: { command: `run ${id}` }, result: `result of ${id}`, failed: false, done: true, ...over });
const question = (id: string, over = {}): ChatItem => ({
  id, t: 'question', question: { id, kind: 'permission', tool: 'Bash', title: 'Codex wants to run a command', input: { command: 'npm test' }, why: null, always: null, mode_after: null, state: 'open', answer: null, ...over },
});
const view = (items: ChatItem[] = [reply('r1')], over: Partial<ChatState> = {}, earlier = false): ChatViewState => ({ state: state(over), items, earlier });
const notice = (id: string, over: Partial<InboxItem> = {}): InboxItem => ({ id, kind: 'reply', session_id: 'c_1', created_at: '2027-01-01T10:00:00Z', first_line: 'text of r1', message: null, path: null, checkout: null, reason: null, is_dir: false, ...over });
const repo = (items: InboxItem[] = [], over: object = {}) => ({
  key: 'r', name: 'shop', conn: { host: 'h', port: 1, token: 't' }, computer: null, row: null,
  status: { key: 'r', status: 'ok', items, sessions: [], chats: [{ id: 'c_1', agent_name: 'Codex', title: 'Fix it', status: 'idle' }], ...over },
}) as unknown as OpenRepo;

let tree: ReactTestRenderer;
let shown: OpenRepo;
const el = (r: OpenRepo, id: string, wanted?: string) => { shown = r; return <AgentChatPage key={id} repo={r} id={id} item={wanted} />; };
const show = (r = repo(), id = 'c_1') => act(async () => { tree = create(el(r, id)); });
const redraw = (r = shown, id = 'c_1') => act(async () => { tree.update(el(r, id)); });
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
type Node = ReturnType<ReactTestRenderer['toJSON']> | string;
const textOf = (n: Node | Node[]): string => (typeof n === 'string' ? n : Array.isArray(n) ? n.map(textOf).join('\n') : n ? textOf((n.children ?? []) as Node[]) : '');
const words = () => textOf(tree.toJSON());
const buttons = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress && typeof x.type !== 'string');
const button = (label: string) => buttons(label)[0];
const press = (label: string) => act(async () => { button(label).props.onPressIn?.(); button(label).props.onPress(); });
const field = () => tree.root.findAllByType(TextInput).find((x) => x.props.accessibilityLabel === 'Write to Codex')!.props;
const type = (text: string) => act(() => field().onChangeText(text));
const list = () => tree.root.findByType(FlatList);

beforeEach(() => {
  jest.useFakeTimers({ now: Date.parse('2027-01-01T10:01:00Z') });
  jest.clearAllMocks();
  mockDrawn.length = 0;
  mockLock.token = 'U';
  Object.assign(mockChat, { view: view(), phase: 'live', refusal: null });
  mockChat.loadEarlier.mockReset().mockResolvedValue(undefined);
  mockVoice.state = { kind: 'idle' };
  mockApi.send.mockReset().mockResolvedValue('m1');
  mockApi.take.mockReset().mockResolvedValue('taken words');
  mockApi.stop.mockReset().mockResolvedValue(undefined);
  mockApi.answer.mockReset().mockResolvedValue(undefined);
  mockApi.spoken.mockReset().mockResolvedValue({ id: 'r1', markdown: 'text of r1', segments: [], created_at: '' });
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
});
afterEach(async () => { await act(async () => tree.unmount()); forgetDrafts('r'); jest.useRealTimers(); });

describe('what it shows', () => {
  it('replies as Markdown with a Copy on code, the owner\u2019s words with the names of their files, and notes', async () => {
    mockChat.view = view([
      { id: 'u', t: 'user', text: 'do it', from: 'owner', files: [{ name: 'shot.png' }] }, { id: 'e', t: 'user', text: 'The command ended.', from: 'eyeball' },
      reply('r1', '**Done**\n\n```\nnpm test\n```'), { id: 'n', t: 'note', text: 'Codex could not sign in.', offer: 'sign_in' },
    ]);
    await show();
    for (const w of ['do it', 'shot.png', 'From Eyeball', 'Done', 'npm test', 'Codex could not sign in.', 'on the computer']) expect(words()).toContain(w);
    expect(words()).not.toContain('**');
    await press('Copy code');
    expect(mockCopy).toHaveBeenCalledWith('npm test');
  });

  it('finished actions are folded; each opens to what it was given and what came of it', async () => {
    mockChat.view = view([action('a'), action('b', { failed: true }), action('c', { failed: true, denied: true, result: null })]);
    await show();
    expect(words()).toContain('3 steps, 1 failed, 1 denied');
    expect(words()).not.toContain('run a');
    await press('3 steps, 1 failed, 1 denied');
    expect(words()).toContain('Bash: run a');
    expect(words()).not.toContain('result of a');
    expect(words()).toMatch(/Failed/);
    expect(words()).toMatch(/Denied/);
    await press('Bash: run a');
    expect(words()).toContain('result of a');
    await press('Bash: run a');
    expect(words()).not.toContain('result of a');
  });

  it('a result that is too long says that it is cut', async () => {
    mockChat.view = view([action('a', { done: false, result: 'x'.repeat(30_000) })]);
    await show();
    await press('Bash: run a, Still running');
    expect(words()).toContain('Cut here. The whole is on the computer.');
    expect(words()).not.toContain('x'.repeat(20_001));
  });

  it('Play reads one reply, as the computer speaks it', async () => {
    mockChat.view = view([reply('r1'), reply('r2', 'half', false)]);
    await show();
    expect(buttons('Play')).toHaveLength(1);
    await press('Play');
    expect(mockApi.spoken.mock.calls).toEqual([['c_1', 'r1', 'U']]);
    expect(mockRead.read).toHaveBeenCalledWith(expect.objectContaining({ id: 'r1' }));
  });

  it('the Play that was tapped shows that it is working', async () => {
    mockChat.view = view([reply('r1'), reply('r2')]);
    let come!: (reply: unknown) => void;
    mockApi.spoken.mockReturnValue(new Promise((done) => { come = done; }));
    await show();
    const busy = () => buttons('Play').map((b) => b.props.accessibilityState.busy);
    await press('Play');
    expect(busy()).toEqual([true, false]);
    await act(async () => come({ id: 'r1', markdown: 'text of r1', segments: [], created_at: '' }));
    expect(busy()).toEqual([false, false]);
    mockApi.spoken.mockRejectedValue(new ApiError('server', 'There is no such reply.'));
    await press('Play');
    expect(busy()).toEqual([false, false]);
  });

  it('a piece of one reply does not draw the others again', async () => {
    const first = reply('r1');
    mockChat.view = view([first, reply('r2', 'half', false)]);
    await show();
    mockDrawn.length = 0;
    mockChat.view = view([first, reply('r2', 'half and more', false)]);
    await redraw();
    expect(mockDrawn).toEqual(['half and more']);
  });
});

describe('the place in the list', () => {
  const scrollTo = (offset: number) => act(() => list().props.onScroll({ nativeEvent: { contentOffset: { y: offset }, layoutMeasurement: { height: 500 }, contentSize: { height: 2000 } } }));
  const measure = async () => {
    act(() => { list().props.onLayout({ nativeEvent: { layout: { height: 500 } } }); list().props.onContentSizeChange(300, 2000); });
    await pass(1000);
  };

  it('stays at the end while it is there, and says New below when it is not', async () => {
    const end = jest.spyOn(FlatList.prototype, 'scrollToEnd').mockImplementation(() => {});
    await show();
    await measure();
    expect(end).toHaveBeenCalled();
    end.mockClear();
    await scrollTo(100);
    expect(button('New below')).toBeUndefined();
    mockChat.view = view([reply('r1', 'text of r1 and more', false)]);
    await redraw();
    act(() => list().props.onContentSizeChange(300, 2100));
    await pass(1000);
    expect(end).not.toHaveBeenCalled();
    await press('New below');
    expect(end).toHaveBeenCalled();
    end.mockRestore();
  });

  it('keeps its place when earlier messages are added, which load once per tap', async () => {
    let done!: () => void;
    mockChat.loadEarlier.mockReturnValue(new Promise<void>((resolve) => { done = resolve; }));
    mockChat.view = view([reply('r1')], {}, true);
    await show();
    expect(list().props.maintainVisibleContentPosition).toEqual({ minIndexForVisible: 0 });
    await press('Earlier messages');
    await press('Earlier messages');
    expect(mockChat.loadEarlier).toHaveBeenCalledTimes(1);
    await act(async () => done());
    await press('Earlier messages');
    expect(mockChat.loadEarlier).toHaveBeenCalledTimes(2);
  });

  it('says why the earlier ones did not come', async () => {
    mockChat.loadEarlier.mockRejectedValue(new ApiError('unreachable', 'Could not reach the computer'));
    mockChat.view = view([reply('r1')], {}, true);
    await show();
    await press('Earlier messages');
    expect(words()).toContain('Could not reach the computer');
  });
});

describe('writing', () => {
  it('sends what was typed and empties the field', async () => {
    await show();
    await type(' do it ');
    await press('Send');
    expect(mockApi.send.mock.calls).toEqual([['c_1', 'do it', 'U']]);
    expect(field().value).toBe('');
  });

  it('is sent once, and the words stay where it failed or may have', async () => {
    let fail!: (e: unknown) => void;
    mockApi.send.mockReturnValue(new Promise((_r, reject) => { fail = reject; }));
    await show();
    await type('do it');
    await press('Send');
    expect(button('Send').props.disabled).toBe(true);
    await press('Send');
    await act(async () => fail(new ApiError('unreachable', 'x')));
    expect(field().value).toBe('do it');
    expect(words()).toContain('It is not known whether your message arrived. Look at the chat before you send it again.');
    await pass(60_000);
    expect(mockApi.send).toHaveBeenCalledTimes(1);
    mockApi.send.mockRejectedValue(new ApiError('server', 'This chat has ended.'));
    await press('Send');
    expect(words()).toContain('Not sent: This chat has ended.');
    expect(field().value).toBe('do it');
  });

  it('a refused unlock is forgotten', async () => {
    mockApi.send.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
    await show();
    await type('do it');
    await press('Send');
    expect(mockLock.forget).toHaveBeenCalledWith(shown.conn, 'U');
    expect(field().value).toBe('do it');
  });

  it('while a question is open the words are a message, never an answer; the card stands above the field', async () => {
    mockChat.view = view([reply('r1'), question('q1')], { status: 'asking' });
    await show();
    expect(words()).toContain('Codex wants to use');
    const inDock = tree.root.findAll((x) => x.props.testID === 'dock')[0];
    expect(textOf(inDock.findAll((x) => (x.type as unknown) === 'Text').flatMap((x) => x.children as string[]).filter((c) => typeof c === 'string'))).toContain('Codex wants to use');
    expect(field().editable).toBe(true);
    await type('yes');
    await press('Send');
    expect(mockApi.send.mock.calls).toEqual([['c_1', 'yes', 'U']]);
    expect(mockApi.answer).not.toHaveBeenCalled();
    expect(tree.root.findAll((x) => (x.type as unknown) === ScrollView || x.type === ScrollView).some((x) => x.props.keyboardShouldPersistTaps === 'handled')).toBe(true);
  });

  it('a question that is over is one line in the list, and has no card', async () => {
    mockChat.view = view([question('q1', { state: 'answered', answer: { answer: 'allow', reason: null, answers: null } })]);
    await show();
    expect(words()).toContain('Allowed once');
    expect(tree.root.findAll((x) => x.props.testID === 'question')).toHaveLength(0);
  });

  it('Stop shows while it works or asks', async () => {
    await show();
    expect(button('Stop')).toBeUndefined();
    mockChat.view = view([reply('r1')], { status: 'asking' });
    await redraw();
    expect(button('Stop')).toBeDefined();
    mockChat.view = view([reply('r1')], { status: 'working' });
    await redraw();
    expect(words()).toContain('Codex is working…');
    await press('Stop');
    expect(mockApi.stop.mock.calls).toEqual([['c_1', 'U']]);
  });

  it('a message that waits can be taken back into an empty field', async () => {
    mockChat.view = view([reply('r1')], { status: 'working', queue: [{ id: 'm1', text: 'and this', held: false }, { id: 'm2', text: 'with a file', held: true, files: [{ id: 'f', name: 'a.png', size: 1 }] }] });
    await show();
    for (const w of ['and this', 'Waits for its turn.', 'Held back. Goes out with your next message.', 'a.png']) expect(words()).toContain(w);
    // One with files is taken back where they can be attached.
    expect(buttons('Take back')).toHaveLength(1);
    await type('something');
    expect(button('Take back').props.disabled).toBe(true);
    await type('');
    await press('Take back');
    expect(mockApi.take.mock.calls).toEqual([['c_1', 'm1', 'U']]);
    expect(field().value).toBe('taken words');
  });

  it('a take back that comes late does not overwrite what was written, nor reach another chat', async () => {
    let give!: (text: string) => void;
    mockApi.take.mockReturnValue(new Promise((resolve) => { give = resolve; }));
    mockChat.view = view([reply('r1')], { status: 'working', queue: [{ id: 'm1', text: 'and this', held: false }] });
    await show();
    await press('Take back');
    await type('new words');
    mockChat.view = view();
    await redraw(repo(), 'c_2');
    expect(field().value).toBe('');
    await act(async () => give('and this'));
    expect(field().value).toBe('');
    await redraw(repo(), 'c_1');
    expect(field().value).toBe('and this\nnew words');
  });

  it('speaking: the take is reviewed on the card, and the microphone says whom it records for', async () => {
    mockChat.view = view([question('q1')], { status: 'asking' });
    await show();
    await press('Speak to Codex');
    expect(mockVoice.record).toHaveBeenCalledWith({ server: 'r', session: 'c_1' });
    mockVoice.state = { kind: 'review', target: { server: 'r', session: 'c_1' }, take: { uri: 'u', durationMs: 1000 }, error: null };
    await redraw();
    await press('Send your message to Codex');
    expect(mockVoice.send).toHaveBeenCalled();
    expect(mockApi.answer).not.toHaveBeenCalled();
  });

  it('a command that was handed over leads to its terminal', async () => {
    mockChat.view = view([reply('r1')], { handoffs: [{ id: 'h1', text: 'sudo make' }] });
    await show(repo([], { sessions: [{ id: 't1', handoff: { id: 'h1' } }] }));
    await press('Codex opened a command for you');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/terminal?session=t1');
  });
});

describe('when it can not be followed', () => {
  it('locked: only who it is and Unlock', async () => {
    Object.assign(mockChat, { phase: 'locked', view: { state: null, items: [], earlier: false } });
    mockLock.token = undefined;
    await show(repo([notice('n1')]));
    expect(words()).toContain('Codex');
    expect(words()).not.toContain('text of r1');
    expect(tree.root.findAllByType(TextInput)).toHaveLength(0);
    await press('Unlock');
    expect(mockUnlock).toHaveBeenCalled();
    expect(mockDismiss).not.toHaveBeenCalled();
  });

  it.each([['no_password', 'eyeball terminal-password'], ['locked_out', 'locked out of the terminal']])('%s is explained where Unlock is', async (refusal, says) => {
    Object.assign(mockChat, { phase: 'locked', refusal, view: { state: null, items: [], earlier: false } });
    mockLock.token = undefined;
    await show();
    expect(words()).toContain(says);
    expect(button('Unlock')).toBeDefined();
  });

  it('what was unfolded is folded again after a lock', async () => {
    mockChat.view = view([action('a')]);
    await show();
    await press('1 step');
    const kept = mockChat.view;
    Object.assign(mockChat, { phase: 'locked', view: { state: null, items: [], earlier: false } });
    await redraw();
    expect(words()).not.toContain('run a');
    Object.assign(mockChat, { phase: 'live', view: kept });
    await redraw();
    expect(words()).not.toContain('run a');
  });

  it('a chat that is gone says so, and its notices can be put away', async () => {
    Object.assign(mockChat, { phase: 'gone', view: { state: null, items: [], earlier: false } });
    await show(repo([notice('n1'), notice('p1', { kind: 'permission', message: 'Codex wants to use Bash' })], { chats: [] }));
    expect(words()).toContain('This chat is gone.');
    expect(words()).toContain('Resume it on the computer');
    expect(words()).toContain('Codex wants to use Bash');
    expect(tree.root.findAllByType(TextInput)).toHaveLength(0);
    await press('Dismiss: Codex wants to use Bash');
    expect(mockDismiss).toHaveBeenCalledWith('r', 'p1');
    await press('Dismiss');
    expect(mockDismiss).toHaveBeenCalledWith('r', 'n1');
  });

  it('an ended one says so and why, and takes no words', async () => {
    mockChat.view = view([reply('r1')], { status: 'ended', reason: 'Codex stopped by itself.' });
    await show();
    for (const w of ['text of r1', 'This chat has ended.', 'Codex stopped by itself.', 'Resume it on the computer']) expect(words()).toContain(w);
    expect(tree.root.findAllByType(TextInput)).toHaveLength(0);
  });

  it('before the first snapshot it loads, and says when the computer does not answer', async () => {
    Object.assign(mockChat, { phase: 'connecting', view: { state: null, items: [], earlier: false } });
    await show();
    expect(words()).toContain('Loading…');
    mockChat.phase = 'away';
    await redraw();
    expect(words()).toContain('Connecting again…');
  });
});

describe('reply notices', () => {
  const seen = (...ids: string[]) => act(async () => { list().props.onViewableItemsChanged({ viewableItems: ids.map((id) => ({ item: { id } })) }); });

  it('are put away once their reply was on the screen', async () => {
    mockChat.view = view([reply('r1'), reply('r2')]);
    await show(repo([notice('n1')]));
    expect(mockDismiss).not.toHaveBeenCalled();
    await seen('r2');
    expect(mockDismiss).not.toHaveBeenCalled();
    await seen('r1');
    expect(mockDismiss).toHaveBeenCalledWith('r', 'n1');
    // It is not a card as well.
    expect(button('Dismiss')).toBeUndefined();
  });

  it('not while the app is in the background', async () => {
    await show(repo([notice('n1')]));
    Object.defineProperty(AppState, 'currentState', { value: 'background', configurable: true });
    await seen('r1');
    expect(mockDismiss).not.toHaveBeenCalled();
  });

  it('the one that a line of For you leads to is opened at its reply', async () => {
    const scroll = jest.spyOn(FlatList.prototype, 'scrollToIndex').mockImplementation(() => {});
    mockChat.view = view([reply('r1'), reply('r2')]);
    const r = repo([notice('n1')]);
    await act(async () => { tree = create(el(r, 'c_1', 'n1')); });
    expect(scroll.mock.calls).toEqual([[{ index: 0, animated: false, viewPosition: 0 }]]);
    scroll.mockRestore();
  });

  it('one whose reply is not in the list is a card', async () => {
    await show(repo([notice('n9', { first_line: 'An older one' })]));
    expect(words()).toContain('An older one');
    expect(button('Dismiss')).toBeDefined();
  });
});

describe('a finger on the list', () => {
  const at = (offset: number, content: number) => ({ nativeEvent: { contentOffset: { y: offset }, layoutMeasurement: { height: 500 }, contentSize: { height: content } } });
  const event = (name: string, offset: number, content: number) => act(() => { list().props[name]?.(at(offset, content)); });
  const grow = async (content: number, text: string) => {
    mockChat.view = view([reply('r1', text, false)]);
    await redraw();
    act(() => list().props.onContentSizeChange(300, content));
  };
  let end: jest.SpyInstance;
  beforeEach(async () => {
    end = jest.spyOn(FlatList.prototype, 'scrollToEnd').mockImplementation(() => {});
    await show();
    act(() => { list().props.onLayout({ nativeEvent: { layout: { height: 500 } } }); list().props.onContentSizeChange(300, 2000); });
    await pass(1000);
    await event('onScroll', 1500, 2000);
    await grow(2050, 'more');
    await pass(50);
    end.mockClear();
  });
  afterEach(() => end.mockRestore());

  it('ends the following, also between two pieces of text that come quickly', async () => {
    await event('onScrollBeginDrag', 1550, 2050);
    await event('onScroll', 900, 2050);
    await pass(50);
    await grow(2100, 'more and more');
    await pass(50);
    await event('onScroll', 800, 2100);
    await grow(2150, 'more and more and more');
    expect(end).not.toHaveBeenCalled();
    await event('onScrollEndDrag', 800, 2150);
    await pass(1000);
    await grow(2200, 'more and more and more and more');
    await pass(1000);
    expect(end).not.toHaveBeenCalled();
    expect(button('New below')).toBeDefined();
  });

  it('is waited for while the list glides, and one that ends at the end follows again', async () => {
    await event('onScrollBeginDrag', 1550, 2050);
    await event('onScrollEndDrag', 1400, 2050);
    await event('onMomentumScrollBegin', 1400, 2050);
    // A glide tells of each place it passes.
    for (let i = 1; i <= 5; i += 1) {
      await pass(200);
      await event('onScroll', 1400 - i, 2050);
    }
    await grow(2100, 'more and more');
    await event('onScroll', 1450, 2100);
    expect(end).not.toHaveBeenCalled();
    await event('onMomentumScrollEnd', 1600, 2100);
    await pass(1000);
    expect(button('New below')).toBeUndefined();
    await grow(2150, 'more and more and more');
    expect(end).toHaveBeenCalled();
  });
});

describe('a list that is not told that the finger left', () => {
  const at = (offset: number, content: number) => ({ nativeEvent: { contentOffset: { y: offset }, layoutMeasurement: { height: 500 }, contentSize: { height: content } } });
  const event = (name: string, offset: number, content: number) => act(() => { list().props[name](at(offset, content)); });
  const grow = async (content: number) => {
    mockChat.view = view([reply('r1', 'x'.repeat(content), false)]);
    await redraw();
    act(() => list().props.onContentSizeChange(300, content));
    await pass(1000);
  };
  let end: jest.SpyInstance;
  beforeEach(async () => {
    end = jest.spyOn(FlatList.prototype, 'scrollToEnd').mockImplementation(() => {});
    await show();
    act(() => { list().props.onLayout({ nativeEvent: { layout: { height: 500 } } }); list().props.onContentSizeChange(300, 2000); });
    await pass(1000);
    await event('onScroll', 1500, 2000);
    end.mockClear();
  });
  afterEach(() => end.mockRestore());
  const drag = async (to: number) => {
    await event('onScrollBeginDrag', 1500, 2000);
    await event('onScroll', to, 2000);
  };
  const glide = async (to: number) => {
    await event('onScrollBeginDrag', 1500, 2000);
    await event('onScrollEndDrag', 1400, 2000);
    await event('onMomentumScrollBegin', 1400, 2000);
    await event('onScroll', to, 2000);
  };

  it.each([['a drag', drag], ['a glide', glide]])('%s without an end, at the end, is followed again', async (_what, move) => {
    await move(1500);
    await pass(5000);
    await grow(2100);
    expect(end).toHaveBeenCalled();
    expect(button('New below')).toBeUndefined();
  });

  it.each([['a drag', drag], ['a glide', glide]])('%s without an end, away from the end, pulls nobody back', async (_what, move) => {
    await move(700);
    await pass(5000);
    await grow(2100);
    expect(end).not.toHaveBeenCalled();
    expect(button('New below')).toBeDefined();
  });

  it('a finger that rests near the end for long is left there, and may drag on', async () => {
    await drag(1480);
    await pass(60_000);
    await grow(2100);
    await event('onScroll', 1470, 2100);
    await grow(2200);
    await event('onScroll', 900, 2200);
    await grow(2300);
    expect(end).not.toHaveBeenCalled();
  });

  it('a clear move up without a drag leaves the end, also right after a growth', async () => {
    await act(async () => list().props.onContentSizeChange(300, 2050));
    await event('onScroll', 1550, 2050);
    await event('onScroll', 900, 2050);
    end.mockClear();
    await grow(2100);
    expect(end).not.toHaveBeenCalled();
  });

  it('a little move at the end is not leaving it', async () => {
    await event('onScroll', 1480, 2000);
    await grow(2100);
    expect(end).toHaveBeenCalled();
  });
});

describe('what is opened, and what is new', () => {
  const measured = async () => {
    const end = jest.spyOn(FlatList.prototype, 'scrollToEnd').mockImplementation(() => {});
    await show(repo([notice('n9', { first_line: 'An older one' })]));
    act(() => { list().props.onLayout({ nativeEvent: { layout: { height: 500 } } }); list().props.onContentSizeChange(300, 2000); });
    await pass(1000);
    end.mockClear();
    return end;
  };

  it('opening an action at the end does not jump past what was opened', async () => {
    mockChat.view = view([action('a')]);
    const end = await measured();
    await press('1 step');
    act(() => list().props.onContentSizeChange(300, 2400));
    await pass(1000);
    expect(end).not.toHaveBeenCalled();
    end.mockRestore();
  });

  it('an action opened while it ran stays open when it folds into a run', async () => {
    mockChat.view = view([action('a', { done: false, result: 'so far' })]);
    await show();
    await press('Bash: run a, Still running');
    mockChat.view = view([action('a')]);
    await redraw();
    expect(words()).toContain('result of a');
    await press('1 step');
    expect(words()).not.toContain('run a');
    await press('1 step');
    expect(words()).not.toContain('result of a');
  });

  it('a notice card that is put away is nothing new below', async () => {
    const end = await measured();
    act(() => list().props.onScroll({ nativeEvent: { contentOffset: { y: 100 }, layoutMeasurement: { height: 500 }, contentSize: { height: 2000 } } }));
    await redraw(repo([]));
    expect(button('New below')).toBeUndefined();
    end.mockRestore();
  });

  it('a notice that comes after its reply was on the screen is put away', async () => {
    await show();
    await act(async () => { list().props.onViewableItemsChanged({ viewableItems: [{ item: { id: 'r1' } }] }); });
    await redraw(repo([notice('n1')]));
    expect(mockDismiss).toHaveBeenCalledWith('r', 'n1');
  });
});

it('a notice is put away only while the chat is live', async () => {
  mockChat.phase = 'away';
  await show(repo([notice('n1')]));
  await act(async () => { list().props.onViewableItemsChanged({ viewableItems: [{ item: { id: 'r1' } }] }); });
  expect(mockDismiss).not.toHaveBeenCalled();
  mockChat.phase = 'live';
  await redraw();
  expect(mockDismiss).toHaveBeenCalledWith('r', 'n1');
});

describe('words that were not sent', () => {
  const queue = [{ id: 'm1', text: 'queued words', held: true, files: [{ id: 'f', name: 'a.png', size: 1 }] }];

  it.each(['ended', 'gone'])('stand under Not sent in a chat that is %s', async (how) => {
    mockApi.send.mockRejectedValue(new ApiError('server', 'This chat has ended.'));
    mockChat.view = view([reply('r1')], { queue });
    await show();
    await type('half written');
    await press('Send');
    if (how === 'gone') mockChat.phase = 'gone';
    else mockChat.view = view([reply('r1')], { status: 'ended', queue });
    await redraw();
    for (const w of ['Not sent', 'queued words', 'File: a.png', 'half written', 'Not sent: This chat has ended.']) expect(words()).toContain(w);
    const texts = tree.root.findAll((x) => (x.type as unknown) === 'Text' && ['queued words', 'half written'].includes(x.props.children));
    expect(texts.map((x) => x.props.selectable)).toEqual([true, true]);
  });

  it('nothing of the kind where all was sent', async () => {
    mockChat.view = view([reply('r1')], { status: 'ended' });
    await show();
    expect(words()).not.toContain('Not sent');
  });
});

describe('a take back whose answer is lost', () => {
  const queued = { queue: [{ id: 'm1', text: 'and this', held: false }], status: 'working' as const };
  const lose = async () => {
    mockApi.take.mockRejectedValueOnce(new ApiError('unreachable', 'Could not reach the computer'));
    mockChat.view = view([reply('r1')], queued);
    await show();
    await press('Take back');
    expect(field().value).toBe('');
    await type('typed since');
  };

  it('gives the words back once the chat shows that it neither waits nor was sent', async () => {
    await lose();
    // The lock comes and goes meanwhile.
    Object.assign(mockChat, { phase: 'locked', view: { state: null, items: [], earlier: false } });
    await redraw();
    Object.assign(mockChat, { phase: 'live', view: view([reply('r1')]) });
    await redraw();
    expect(field().value).toBe('and this\ntyped since');
    await redraw();
    expect(field().value).toBe('and this\ntyped since');
  });

  it('leaves the field where it was sent after all', async () => {
    await lose();
    mockChat.view = view([reply('r1'), { id: 'm1', t: 'user', text: 'and this', from: 'owner' }]);
    await redraw();
    expect(field().value).toBe('typed since');
  });

  it('does not call them not sent in a chat that is gone when it is opened again', async () => {
    await lose();
    await type('');
    await act(async () => tree.unmount());
    Object.assign(mockChat, { phase: 'gone', view: { state: null, items: [], earlier: false } });
    await show();
    expect(words()).toContain('It is not known whether this was sent.');
    expect(words()).toContain('and this');
    expect(words()).not.toContain('Not sent');
  });

  it.each(['before', 'after'])('words that come back %s a send is answered do not double what was sent', async (when) => {
    await lose();
    let sent!: () => void;
    mockApi.send.mockReturnValue(new Promise<void>((done) => { sent = done; }));
    await press('Send');
    const back = async () => { mockChat.view = view([reply('r1')]); await redraw(); };
    if (when === 'before') await back();
    await act(async () => sent());
    if (when === 'after') await back();
    expect(field().value).toBe('and this');
  });

  it.each(['before', 'after'])('nor one taken back and answered %s the send is', async (when) => {
    let taken!: (text: string) => void;
    let sent!: () => void;
    mockApi.take.mockReturnValue(new Promise<string>((done) => { taken = done; }));
    mockApi.send.mockReturnValue(new Promise<void>((done) => { sent = done; }));
    mockChat.view = view([reply('r1')], queued);
    await show();
    await press('Take back');
    await type('typed since');
    await press('Send');
    if (when === 'before') await act(async () => taken('and this'));
    await act(async () => sent());
    if (when === 'after') await act(async () => taken('and this'));
    expect(field().value).toBe('and this');
  });

  it('a second try that is answered brings them once', async () => {
    await lose();
    await type('');
    await press('Take back');
    mockChat.view = view([reply('r1')]);
    await redraw();
    expect(field().value).toBe('taken words');
  });
});

describe('in a chat that is over', () => {
  it('a Play and Earlier messages that fail say so', async () => {
    mockApi.spoken.mockRejectedValue(new ApiError('server', 'There is no such reply.'));
    mockChat.loadEarlier.mockRejectedValue(new ApiError('unreachable', 'Could not reach the computer'));
    mockChat.view = view([reply('r1')], { status: 'ended' }, true);
    await show();
    await press('Play');
    expect(words()).toContain('There is no such reply.');
    await press('Earlier messages');
    expect(words()).toContain('Could not reach the computer');
  });

  it('neither is offered where the chat is gone', async () => {
    mockChat.view = view([reply('r1')], {}, true);
    mockChat.phase = 'gone';
    await show();
    expect(words()).toContain('text of r1');
    expect(button('Play')).toBeUndefined();
    expect(button('Earlier messages')).toBeUndefined();
  });
});

describe('beside the field', () => {
  it('leads to what waits elsewhere in the repo', async () => {
    await show(repo([notice('x', { session_id: 't2' })]));
    await press('1 more from other terminals');
    expect(mockPush).toHaveBeenCalledWith('/repo/r/claude?all=1');
  });

  it('says why nothing can be taken back', async () => {
    mockChat.view = view([reply('r1')], { status: 'working', queue: [{ id: 'm1', text: 'and this', held: false }] });
    await show();
    expect(words()).not.toContain('Empty the field to take a message back.');
    await type('x');
    expect(words()).toContain('Empty the field to take a message back.');
  });

  it('shows what each command is that was handed over', async () => {
    mockChat.view = view([reply('r1')], { handoffs: [{ id: 'h1', text: 'sudo make\u202e' }, { id: 'h2', text: 'git push' }] });
    await show();
    expect(words()).toContain('sudo make\\u{202E}');
    expect(words()).toContain('git push');
  });
});

it('the rules of "Always allow..." stay open though they make the cards higher, and are scrolled to', async () => {
  const always = { rules: ['Bash(npm test)'], saved: 'for this repo' };
  mockChat.view = view([reply('r1'), question('q1', { always })], { status: 'asking' });
  await show();
  const dock = () => tree.root.findAll((x) => x.props.testID === 'dock')[0];
  const lies = (y: number, height: number) => act(async () => { dock().props.onLayout({ nativeEvent: { layout: { x: 0, y, width: 390, height } } }); });
  const scroll = dock().findAllByType(ScrollView)[0];
  const scrollTo = jest.spyOn(scroll.instance, 'scrollTo').mockImplementation(() => {});
  await act(async () => { dock().findAll((x) => x.props.testID === 'question')[0].props.onLayout({ nativeEvent: { layout: { x: 0, y: 30, width: 366, height: 250 } } }); });
  await lies(500, 250);
  await press('Always allow...');
  const rules = () => dock().findAll((x) => x.props.testID === 'rules')[0];
  await act(async () => { rules().props.onLayout({ nativeEvent: { layout: { x: 0, y: 240, width: 340, height: 160 } } }); });
  await lies(340, 410);
  expect(button('Always allow this')).toBeDefined();
  expect(scrollTo.mock.calls).toEqual([[{ y: 270, animated: true }]]);
});
