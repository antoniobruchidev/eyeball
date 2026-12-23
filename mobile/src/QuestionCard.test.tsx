import { ScrollView, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, type Question } from './api';
import { QuestionCard } from './QuestionCard';
import { forgetDrafts } from './drafts';

const mockAnswer = jest.fn();
const mockHide = jest.fn();
const mockLock = { token: 'U' as string | undefined, forget: jest.fn() };
jest.mock('./api', () => ({
  ...jest.requireActual('./api'), answerQuestion: (_c: unknown, ...a: unknown[]) => mockAnswer(...a), hideQuestion: (_c: unknown, ...a: unknown[]) => mockHide(...a),
}));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: { tokenFor: () => mockLock.token, forget: mockLock.forget } }) }));

let n = 0;
const question = (over: Partial<Question> = {}): Question => ({
  id: `q${(n += 1)}`, tool: 'Bash', input: { command: 'npm test', description: 'Runs the tests' }, cut: false, answerable: true, hidden: false, at: '', ...over,
});
const conn = { host: 'h', port: 1, token: 't' };
const did = { onUnlock: jest.fn(), onTerminal: jest.fn(), onChange: jest.fn(), onSaid: jest.fn() };
let tree: ReactTestRenderer;
const card = (q: Question, readAt = Date.now(), moved = 0) => <QuestionCard repo="r" conn={conn} session="s" title="Claude in shop" question={q} readAt={readAt} moved={moved} {...did} />;
const words = () => JSON.stringify(tree.toJSON());
const button = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress)[0];
/** The box whose end has to be seen: `content` high in 200 points. */
const measure = (content = 60) => act(() => {
  const box = tree.root.findAllByType(ScrollView)[0];
  box?.props.onLayout({ nativeEvent: { layout: { height: 200 } } });
  box?.props.onContentSizeChange(300, content);
});
const show = (q: Question, content?: number) => { act(() => { tree = create(card(q)); }); measure(content); };
const change = (q: Question, readAt?: number, moved?: number) => act(() => tree.update(card(q, readAt, moved)));
const pass = (ms: number) => act(() => { jest.advanceTimersByTime(ms); });
const down = (label: string) => act(() => button(label).props.onPressIn());
const up = (label: string) => act(async () => { button(label).props.onPress(); });
const tap = async (label: string) => { down(label); await up(label); };

beforeEach(() => { jest.useFakeTimers(); jest.clearAllMocks(); mockLock.token = 'U'; mockAnswer.mockResolvedValue(undefined); mockHide.mockResolvedValue(undefined); });
afterEach(() => { act(() => tree.unmount()); forgetDrafts('r'); jest.useRealTimers(); });

it('locked: the tool and the way to unlock, and nothing of the command', () => {
  mockLock.token = undefined;
  show(question());
  expect(words()).toContain('Bash');
  expect(words()).not.toContain('npm test');
  expect(button('Allow once')).toBeUndefined();
  act(() => button('Unlock to see and answer').props.onPress());
  expect(did.onUnlock).toHaveBeenCalled();
});

it('Allow sends the id of this question, once, and then the card is gone', async () => {
  const q = question();
  show(q);
  expect(words()).toContain('npm test');
  pass(500);
  await tap('Allow once');
  expect(mockAnswer.mock.calls).toEqual([['s', q.id, { allow: true }, 'U']]);
  expect(tree.toJSON()).toBeNull();
  expect(did.onChange).toHaveBeenCalled();
});

it('Deny sends a no', async () => {
  const q = question();
  show(q);
  pass(500);
  await tap('Deny');
  expect(mockAnswer.mock.calls).toEqual([['s', q.id, { allow: false }, 'U']]);
});

it('two taps answer once, and both are off meanwhile', async () => {
  mockAnswer.mockReturnValue(new Promise(() => {}));
  show(question());
  pass(500);
  down('Allow once');
  const { onPress } = button('Allow once').props;
  await act(async () => { onPress(); onPress(); });
  expect(mockAnswer).toHaveBeenCalledTimes(1);
  expect([button('Allow once').props.disabled, button('Deny').props.disabled]).toEqual([true, true]);
});

describe('a finger that was already there', () => {
  it('does nothing in the first half second, however long it stays down', async () => {
    show(question());
    pass(400);
    down('Allow once');
    pass(2000);
    await up('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
    await tap('Allow once');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
  });
  it('does not answer the question that came under it', async () => {
    show(question());
    pass(5000);
    down('Allow once');
    change(question({ input: { command: 'rm -rf ~' } }));
    measure();
    await up('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(499);
    await tap('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(1);
    await tap('Allow once');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
  });
  it('does not count after the card moved, by itself or with what holds it', async () => {
    const q = question();
    show(q);
    pass(5000);
    const place = (y: number) => act(() => { tree.root.findAll((x) => x.props.testID === 'question')[0].props.onLayout({ nativeEvent: { layout: { x: 0, y, width: 300, height: 200 } } }); });
    place(10);
    pass(5000);
    place(80);
    await tap('Allow once');
    pass(600);
    change(q, undefined, 1);
    await tap('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(500);
    // The same place again is no move.
    place(80);
    await tap('Allow once');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
  });
  it('does not answer as the unlock opens the card', async () => {
    mockLock.token = undefined;
    const q = question();
    show(q);
    pass(5000);
    mockLock.token = 'U';
    change(q);
    measure();
    await tap('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
  });
});

it('what is below the box has to be seen before it can be allowed; Deny can always be', async () => {
  show(question({ input: { command: `npm test${'\nx'.repeat(3)}` } }), 900);
  pass(500);
  expect(button('Allow once').props.disabled).toBe(true);
  expect(button('Deny').props.disabled).toBe(false);
  expect(words()).toContain('There is more below');
  act(() => tree.root.findAllByType(ScrollView)[0].props.onScroll({ nativeEvent: { contentOffset: { y: 700 }, layoutMeasurement: { height: 200 }, contentSize: { height: 900 } } }));
  expect(button('Allow once').props.disabled).toBe(false);
  // Seen once is seen.
  act(() => tree.root.findAllByType(ScrollView)[0].props.onScroll({ nativeEvent: { contentOffset: { y: 0 }, layoutMeasurement: { height: 200 }, contentSize: { height: 900 } } }));
  expect(button('Allow once').props.disabled).toBe(false);
});

it('the next question has to be seen to its end again', () => {
  show(question());
  change(question({ input: { command: 'long' } }));
  expect(button('Allow once').props.disabled).toBe(true);
});

it('spells out what hides, in the command, the description, the tool and the names of the fields', () => {
  show(question({ input: { command: 'ls \u202egnp.exe\x1b[2K', description: 'a\u200bb' } }));
  expect(words()).toContain('\\\\u{202E}');
  expect(words()).toContain('\\\\e');
  expect(words()).toContain('\\\\u{200B}');
  change(question({ tool: 'mcp__x\u202ey', input: { 'na\u2066me': 'v' } }));
  expect(words()).toContain('\\\\u{202E}');
  expect(words()).toContain('\\\\u{2066}');
  expect(words()).not.toMatch(/[\u200b\u202e\u2066]/);
});

it('too long: only Deny, and the terminal', async () => {
  show(question({ cut: true }));
  expect(button('Allow once')).toBeUndefined();
  expect(words()).toContain('Too long to show here');
  act(() => button('Open the terminal').props.onPress());
  expect(did.onTerminal).toHaveBeenCalled();
  pass(500);
  await tap('Deny');
  expect(mockAnswer).toHaveBeenCalledTimes(1);
});

it('only in the terminal: no answer, but it can be put away', async () => {
  const q = question({ answerable: false });
  show(q);
  expect([button('Allow once'), button('Deny')]).toEqual([undefined, undefined]);
  expect(words()).toContain('Only in the terminal now.');
  pass(500);
  await tap('Put away');
  expect(mockHide.mock.calls).toEqual([['s', q.id, 'U']]);
  expect(did.onChange).toHaveBeenCalled();
});

it('no answer in time: says so, tries nothing, and lets the next reading show what is so', async () => {
  mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
  const q = question();
  show(q);
  pass(500);
  await tap('Allow once');
  expect(words()).toContain('It is not known whether your answer arrived');
  pass(60_000);
  await tap('Allow once');
  await tap('Deny');
  expect(mockAnswer).toHaveBeenCalledTimes(1);
  change(q, Date.now() + 1);
  expect(words()).toContain('Your answer may not have arrived');
  await tap('Allow once');
  expect(mockAnswer).toHaveBeenCalledTimes(1);
  pass(500);
  await tap('Deny');
  expect(mockAnswer).toHaveBeenCalledTimes(2);
});

it('the unlock ran out: it is forgotten, and nothing is answered after the next one without a new tap', async () => {
  mockAnswer.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
  const q = question();
  show(q);
  pass(500);
  await tap('Allow once');
  expect(mockLock.forget).toHaveBeenCalledWith(conn, 'U');
  mockLock.token = undefined;
  change(q);
  expect(words()).toContain('The terminal was locked again, so nothing was answered.');
  mockLock.token = 'V';
  change(q, Date.now() + 1);
  pass(60_000);
  expect(mockAnswer).toHaveBeenCalledTimes(1);
});

it('already answered: says so where the card was', async () => {
  mockAnswer.mockRejectedValue(Object.assign(new ApiError('server', 'x'), { reason: 'already_answered' }));
  show(question());
  pass(500);
  await tap('Allow once');
  expect(did.onSaid).toHaveBeenCalledWith('Already answered.');
  expect(button('Allow once')).toBeUndefined();
});

describe('options', () => {
  const input = { questions: [
    { question: 'Which colours?', header: 'Colour', multiSelect: true, options: [{ label: 'Blue', description: 'Calm' }, { label: 'Red', description: 'Loud' }] },
    { question: 'When?', options: [{ label: 'Now', description: '' }] },
  ] };
  it('sends once every question has its answer, own words too', async () => {
    const q = question({ tool: 'AskUserQuestion', input });
    show(q);
    pass(500);
    expect(words()).toContain('Calm');
    expect(button('Send').props.disabled).toBe(true);
    act(() => button('Blue, Calm').props.onPress());
    act(() => button('Red, Loud').props.onPress());
    act(() => tree.root.findAll((x) => x.props.accessibilityLabel === 'Something else' && x.props.onPress).at(-1)!.props.onPress());
    act(() => tree.root.findByType(TextInput).props.onChangeText('tomorrow'));
    expect(button('Send').props.disabled).toBe(false);
    await tap('Send');
    expect(mockAnswer.mock.calls).toEqual([['s', q.id, { answers: { 'Which colours?': 'Blue, Red', 'When?': 'tomorrow' } }, 'U']]);
  });
  it('one choice takes the place of another where only one is allowed', () => {
    show(question({ tool: 'AskUserQuestion', input: { questions: [{ question: 'Q', options: [{ label: 'A' }, { label: 'B' }] }] } }));
    act(() => button('A').props.onPress());
    act(() => button('B').props.onPress());
    expect([button('A'), button('B')].map((b) => b.props.accessibilityState.checked)).toEqual([false, true]);
  });
});

it('a plan is shown whole, to approve or to go on planning', async () => {
  const q = question({ tool: 'ExitPlanMode', input: { plan: '# The plan\n\nFirst **this**.' } });
  show(q);
  expect(words()).toContain('The plan');
  pass(500);
  await tap('Keep planning');
  expect(mockAnswer.mock.calls).toEqual([['s', q.id, { allow: false }, 'U']]);
});
