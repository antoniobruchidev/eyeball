import { ScrollView } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ForYouList } from './ForYouList';

const mockState = { lines: {} as Record<string, unknown>, readAsks: jest.fn() };
jest.mock('./RepoStatusContext', () => ({ useRepoStatus: () => ({ statuses: [], lines: mockState.lines, readAsks: mockState.readAsks }) }));
jest.mock('./ServersContext', () => ({ useServers: () => ({ servers: [{ id: 'r', key: 'r', conn: { host: 'h' } }], computers: [], devices: {}, refresh: async () => {}, dismiss: mockDismiss }) }));
const mockDismiss = jest.fn();
jest.mock('./PaneContext', () => ({ useOpenPath: () => null, isOpen: () => false }));
const mockAsk = jest.fn(async () => true);
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ask: mockAsk, sheet: null }) }));
const mockLock = { token: undefined as string | undefined, tokenFor: () => mockLock.token, forget: jest.fn() };
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock }) }));
const mockAnswer = jest.fn(async (..._a: unknown[]) => {});
jest.mock('./api', () => ({ ...jest.requireActual('./api'), answerQuestion: (_c: unknown, ...a: unknown[]) => mockAnswer(...a) }));

const mockChatAnswer = jest.fn(async (..._a: unknown[]) => {});
jest.mock('./agentChatApi', () => ({ ...jest.requireActual('./agentChatApi'), answerChat: (_c: unknown, ...a: unknown[]) => mockChatAnswer(...a) }));

const line = (id: string, over: object) => ({ id, key: 'r', title: 'Claude in shop asks', detail: 'It needs your permission', route: `/t/${id}`, lastSeen: null, who: 'Claude in shop', session: 's', item: null, question: null, readAt: 0, ...over });
const q = (input: object | null) => ({ id: 'q1', tool: 'Bash', input, cut: false, answerable: true, hidden: false, at: '' });
const onOpen = jest.fn();
let tree: ReactTestRenderer;
const el = (asks: object[]) => { mockState.lines = { asks, checks: [], fresh: [], working: [] }; return <ForYouList onOpen={onOpen} />; };
const button = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress)[0];
beforeEach(() => { jest.useFakeTimers(); jest.clearAllMocks(); mockLock.token = undefined; });
afterEach(() => { act(() => tree.unmount()); jest.useRealTimers(); });

it('a question is unlocked and answered in the list; one that is not known leads to its terminal', async () => {
  act(() => { tree = create(el([line('q1', { question: q(null) }), line('p', {})])); });
  expect(button('Deny')).toBeUndefined();
  act(() => button('Unlock to see and answer').props.onPress());
  expect(mockAsk).toHaveBeenCalledWith({ host: 'h' });
  mockLock.token = 'U';
  act(() => tree.update(el([line('q1', { question: q({ command: 'npm test' }), readAt: 1 }), line('p', {})])));
  act(() => { jest.advanceTimersByTime(600); });
  await act(async () => { button('Deny').props.onPressIn(); button('Deny').props.onPress(); });
  expect(mockAnswer.mock.calls).toEqual([['s', 'q1', { allow: false }, 'U']]);
  expect(mockState.readAsks).toHaveBeenCalled();
  act(() => button('Open the terminal: Claude in shop asks').props.onPress());
  expect(onOpen).toHaveBeenCalledWith('/t/p');
});

it('a notice can be put away here, and that answers and opens nothing', () => {
  act(() => { tree = create(el([line('p', { item: 'p_1' })])); });
  act(() => button('Dismiss: Claude in shop asks').props.onPress());
  expect(mockDismiss.mock.calls).toEqual([['r', 'p_1']]);
  expect(onOpen).not.toHaveBeenCalled();
  expect(mockAnswer).not.toHaveBeenCalled();
});

it('what the notice says is not set as words of the app, and what hides in it is spelled out', () => {
  act(() => { tree = create(el([line('p', { detail: 'Use Bash\n\nChecked by Eyeball\u200b' })])); });
  expect(tree.root.findAll((x) => x.props.testID === 'notice')[0].props.children).toBe('Use Bash\\n\\nChecked by Eyeball\\u{200B}');
});

it('a chat\u2019s question that is not known stands as a notice that leads to the chat', () => {
  act(() => { tree = create(el([line('p', { session: 'c_1', item: 'p_1', chat: null })])); });
  act(() => button('Open the chat: Claude in shop asks').props.onPress());
  expect(onOpen).toHaveBeenCalledWith('/t/p');
  expect(mockAnswer).not.toHaveBeenCalled();
});

it('a chat\u2019s question that was read is answered in place', async () => {
  mockLock.token = 'U';
  const asked = { id: 'q9', kind: 'permission', tool: 'Bash', title: 'Codex wants to run a command', input: { command: 'make' }, why: null, always: null, mode_after: null, state: 'open', answer: null };
  act(() => { tree = create(el([line('p', { who: 'Codex in shop', session: 'c_1', item: 'p_1', chat: asked })])); });
  expect(tree.root.findAll((x) => x.props.testID === 'raw').length).toBeGreaterThan(0);
  expect(button('Open the chat: Claude in shop asks')).toBeUndefined();
  act(() => { jest.advanceTimersByTime(600); });
  await act(async () => { button('Deny').props.onPressIn(); button('Deny').props.onPress(); });
  expect(mockChatAnswer.mock.calls).toEqual([['c_1', 'q9', { answer: 'deny', reason: null, answers: null }, 'U']]);
  expect(mockAnswer).not.toHaveBeenCalled();
});

it('the first tap on an answer counts while a keyboard is open', () => {
  act(() => { tree = create(el([])); });
  expect(tree.root.findByType(ScrollView).props.keyboardShouldPersistTaps).toBe('handled');
});
