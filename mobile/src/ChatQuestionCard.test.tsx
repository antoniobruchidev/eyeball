import { ScrollView, StyleSheet, TextInput } from 'react-native';
import { act, create, type ReactTestInstance, type ReactTestRenderer } from 'react-test-renderer';
import type { ChatQuestion } from './agentChatApi';
import { ApiError } from './api';
import { SETTLE_MS } from './ask';
import { ChatQuestionCard, ClosedQuestion } from './ChatQuestionCard';
import { forgetDrafts } from './drafts';

const mockAnswer = jest.fn();
const mockOpen = jest.fn();
const mockLock = { token: 'U' as string | undefined, forget: jest.fn() };
jest.mock('./agentChatApi', () => ({
  ...jest.requireActual('./agentChatApi'), answerChat: (_c: unknown, ...a: unknown[]) => mockAnswer(...a), openQuestions: (_c: unknown, ...a: unknown[]) => mockOpen(...a),
}));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: { tokenFor: () => mockLock.token, forget: mockLock.forget } }) }));

let n = 0;
const question = (over: Partial<ChatQuestion> = {}): ChatQuestion => ({
  id: `c${(n += 1)}`, kind: 'permission', tool: 'Bash', title: 'Claude wants to run a command', input: { command: 'npm test' }, why: null, always: null,
  mode_after: null, state: 'open', answer: null, ...over,
});
const ALWAYS = { rules: ['Bash(npm test)', 'Bash(npm\u200b run)'], saved: 'for this repo, on this computer only' };
const conn = { host: 'h', port: 1, token: 't' };
const onUnlock = jest.fn();
let tree: ReactTestRenderer;
const card = (q: ChatQuestion, moved = 0) => <ChatQuestionCard repo="r" conn={conn} chat="c_1" agentName="Codex" question={q} moved={moved} onUnlock={onUnlock} />;
const words = () => JSON.stringify(tree.toJSON());
const said = () => {
  const out: string[] = [];
  const walk = (x: unknown): void => { if (typeof x === 'string') out.push(x); else if (Array.isArray(x)) x.forEach(walk); else if (x) walk((x as { children: unknown }).children); };
  walk(tree.toJSON());
  return out.join('');
};
const button = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress)[0];
const box = () => tree.root.findAllByType(ScrollView)[0]?.props;
const measure = (content = 60) => {
  act(() => box()?.onLayout?.({ nativeEvent: { layout: { width: 302, height: 200 } } }));
  act(() => box()?.onContentSizeChange?.(300, content));
  act(() => { jest.advanceTimersByTime(SETTLE_MS); });
};
const scrolled = (y: number) => act(() => box().onScroll({ nativeEvent: { contentOffset: { y }, layoutMeasurement: { height: 200, width: 302 }, contentSize: { height: 900, width: 300 } } }));
const show = (q: ChatQuestion, content?: number) => { act(() => { tree = create(card(q)); }); measure(content); };
const change = (q: ChatQuestion, moved?: number) => act(() => tree.update(card(q, moved)));
const pass = (ms: number) => act(() => { jest.advanceTimersByTime(ms); });
const passAsync = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const down = (label: string) => act(() => button(label).props.onPressIn());
const up = (label: string) => act(async () => { button(label).props.onPress(); });
const tap = async (label: string) => { down(label); await up(label); };
const place = (y: number, height = 200) => act(() => { tree.root.findAll((x) => x.props.testID === 'question')[0].props.onLayout({ nativeEvent: { layout: { x: 0, y, width: 300, height } } }); });
const press = (label: string) => act(() => button(label).props.onPress());
/** The words in the frame of that name. */
const framed = (name: string) => {
  const of = (x: unknown): string => (typeof x === 'string' ? x : Array.isArray(x) ? x.map(of).join('') : x ? of((x as { children: unknown }).children) : '');
  const [node] = tree.root.findAll((x) => x.props.testID === name && typeof x.type === 'string');
  return node && of(node.children.map(function json(c): unknown { return typeof c === 'string' ? c : { children: c.children.map(json) }; }));
};
const write = (text: string) => act(() => tree.root.findByType(TextInput).props.onChangeText(text));
const yes = { answer: 'allow', reason: null, answers: null };

beforeEach(() => { jest.useFakeTimers(); jest.clearAllMocks(); mockLock.token = 'U'; mockAnswer.mockResolvedValue(undefined); mockOpen.mockResolvedValue([]); });
afterEach(() => { act(() => tree.unmount()); forgetDrafts('r'); jest.useRealTimers(); });

it('locked: who asks and the way to unlock, and nothing of the question', () => {
  mockLock.token = undefined;
  show(question({ why: 'WHY', folder: '/w/FOLDER', always: ALWAYS }));
  expect(said()).toContain('Codex asks you something');
  for (const w of ['npm test', 'Bash', 'WHY', 'FOLDER']) expect(words()).not.toContain(w);
  expect(button('Allow once')).toBeUndefined();
  press('Unlock to see and answer');
  expect(onUnlock).toHaveBeenCalled();
});

it('Allow sends a yes for this question of this chat, once, and the card is gone', async () => {
  const q = question();
  show(q);
  expect(said()).toContain('Codex wants to use');
  expect(said()).toContain('npm test');
  pass(500);
  await tap('Allow once');
  expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, yes, 'U']]);
  expect(tree.toJSON()).toBeNull();
});

it('it can not be put away, and no terminal is offered', () => {
  show(question());
  expect(button('Put away')).toBeUndefined();
  expect(button('Open the terminal')).toBeUndefined();
});

it.each<[string, string | null]>([['  ', null], [' Use the other one ', 'Use the other one']])('Deny sends the reason %j as %j', async (typed, reason) => {
  const q = question();
  show(q);
  write(typed);
  expect(mockAnswer).not.toHaveBeenCalled();
  expect(tree.root.findByType(TextInput).props.onSubmitEditing).toBeUndefined();
  pass(500);
  await tap('Deny');
  expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'deny', reason, answers: null }, 'U']]);
});

it('a yes carries no words, whatever was typed', async () => {
  const q = question();
  show(q);
  write('no, never');
  pass(500);
  await tap('Allow once');
  expect(mockAnswer.mock.calls[0][2]).toEqual(yes);
});

it('a finger that was there before this question does not answer it', async () => {
  show(question());
  pass(5000);
  down('Allow once');
  change(question({ input: { command: 'rm -rf ~' } }));
  measure();
  await up('Allow once');
  expect(mockAnswer).not.toHaveBeenCalled();
});

it.each<[string, Partial<ChatQuestion>, Partial<ChatQuestion>]>([
  ['the mode that approval sets', { kind: 'plan', input: { plan: 'p' }, mode_after: 'default' }, { mode_after: 'acceptEdits' }],
  ['the folder', { folder: '/w' }, { folder: undefined }],
])('a finger does not count once %s changed under it', async (_what, first, then) => {
  const q = question(first);
  show(q);
  pass(5000);
  const label = q.kind === 'plan' ? 'Approve (Asks first)' : 'Allow once';
  down(label);
  change({ ...q, ...then });
  await up(q.kind === 'plan' ? 'Approve (Accepts edits)' : label);
  expect(mockAnswer).not.toHaveBeenCalled();
});

it('what is below the box has to be seen before a yes', () => {
  show(question({ always: ALWAYS }), 900);
  expect(button('Allow once').props.disabled).toBe(true);
  press('Always allow...');
  expect(button('Always allow this').props.disabled).toBe(true);
  expect(button('Deny').props.disabled).toBe(false);
  scrolled(700);
  expect([button('Allow once'), button('Always allow this')].map((b) => b.props.disabled)).toEqual([false, false]);
});

it('says why and where it runs, marked where something hides, and names every field', () => {
  show(question({ why: 'Leaves\u200b the sandbox', folder: '/w/other\u202e', input: { command: 'ls', host: 'HOST', 'also asks for': { 'may use the network': true } } }));
  expect(said()).toContain('Runs in');
  expect(framed('folder')).toBe('/w/other\\u{202E}');
  expect(said()).toContain('Why this is asked');
  expect(said()).toContain('Leaves\\u{200B} the sandbox');
  for (const w of ['host', 'HOST', 'also asks for', 'may use the network']) expect(said()).toContain(w);
});

describe('always', () => {
  it('is not offered where there is no rule, nor for a choice or a plan', () => {
    show(question());
    expect(button('Always allow...')).toBeUndefined();
    change(question({ kind: 'plan', input: { plan: 'p' }, always: ALWAYS }));
    expect(button('Always allow...')).toBeUndefined();
    change(question({ always: { rules: [], saved: 's' } }));
    expect(button('Always allow...')).toBeUndefined();
  });
  it('the first tap opens the exact rules and sends nothing; only the button there sends it', async () => {
    const q = question({ always: ALWAYS });
    show(q);
    pass(500);
    expect(said()).not.toContain('Bash(npm test)');
    expect(button('Always allow this')).toBeUndefined();
    press('Always allow...');
    expect(mockAnswer).not.toHaveBeenCalled();
    expect(said()).toContain('Bash(npm test)');
    expect(said()).toContain('Bash(npm\\u{200B} run)');
    expect(framed('saved')).toBe('for this repo, on this computer only');
    // Just opened: a finger that comes now is too soon.
    await tap('Always allow this');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(500);
    await tap('Always allow this');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'always', reason: null, answers: null }, 'U']]);
  });
  it('the card growing with its own rules does not close them', () => {
    show(question({ always: ALWAYS }));
    place(10);
    press('Always allow...');
    place(10, 420);
    expect(button('Always allow this')).toBeDefined();
  });
  it('what holds the card moving with it does not close them, but a finger has to wait again', async () => {
    const q = question({ always: ALWAYS });
    show(q);
    press('Always allow...');
    pass(500);
    change(q, 1);
    await tap('Always allow this');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(500);
    await tap('Always allow this');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'always', reason: null, answers: null }, 'U']]);
  });
  it.each(['another question', 'placed elsewhere', 'locked'])('starts over when %s', (what) => {
    const q = question({ always: ALWAYS });
    show(q);
    place(10);
    press('Always allow...');
    if (what === 'another question') change(question({ always: ALWAYS }));
    if (what === 'placed elsewhere') place(80);
    if (what === 'locked') { mockLock.token = undefined; change(q); mockLock.token = 'U'; change(q); }
    expect(button('Always allow this')).toBeUndefined();
    expect(button('Always allow...')).toBeDefined();
  });
  it('a rule too long to show can not be set here, and it says so', () => {
    show(question({ always: { rules: ['a\u200b'.repeat(2000)], saved: 's' } }));
    press('Always allow...');
    expect(button('Always allow this')).toBeUndefined();
    expect(said()).toContain('Too long to show all of it here. Set it on the computer.');
    expect(button('Allow once')).toBeDefined();
  });
});

describe('a choice', () => {
  const input = { questions: [
    { question: 'Which?', header: 'Colour', multiSelect: false, options: [{ label: 'Blue', description: 'Calm' }] },
    { question: 'Name it?', multiSelect: false },
  ] };
  it('sends its answers', async () => {
    const q = question({ kind: 'choice', tool: 'question', title: 'Codex has a question', input });
    show(q);
    expect(said()).toContain('Codex asks you something');
    pass(500);
    expect(button('Send').props.disabled).toBe(true);
    press('Blue, Calm');
    act(() => tree.root.findAll((x) => x.props.accessibilityLabel === 'Something else' && x.props.onPress).at(-1)!.props.onPress());
    act(() => tree.root.findAllByType(TextInput)[0].props.onChangeText('Max'));
    pass(500);
    await tap('Send');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'allow', reason: null, answers: { 'Which?': 'Blue', 'Name it?': 'Max' } }, 'U']]);
  });
  it('of an unknown shape can only be denied', async () => {
    const q = question({ kind: 'choice', tool: 'AskUserQuestion', input: { questions: 'all of them' } });
    show(q);
    expect(button('Send')).toBeUndefined();
    expect(button('Allow once')).toBeUndefined();
    expect(said()).toContain('all of them');
    expect(said()).toContain('Answer it on the computer.');
    pass(500);
    await tap('Deny');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'deny', reason: null, answers: null }, 'U']]);
  });
});

describe('a plan', () => {
  const plan = (mode_after: string | null) => question({ kind: 'plan', tool: 'plan', input: { plan: '# Do it' }, mode_after });
  it('is approved, or planned further', async () => {
    const q = plan('acceptEdits');
    show(q);
    expect(said()).toContain('Codex has a plan');
    expect(said()).toContain('# Do it');
    pass(500);
    await tap('Approve (Accepts edits)');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, yes, 'U']]);
  });
  it('with no mode named', async () => {
    const q = plan(null);
    show(q);
    write('Smaller steps');
    expect(button('Approve')).toBeDefined();
    pass(500);
    await tap('Keep planning');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, { answer: 'deny', reason: 'Smaller steps', answers: null }, 'U']]);
  });
});

describe('when the answer does not go through', () => {
  const refusal = (message: string) => Object.assign(new ApiError('server', message));
  it.each([
    ['Already answered.', () => refusal('Already answered.')],
    ['This is no longer asked.', () => refusal('This is no longer asked.')],
    ['There is no such chat.', () => new ApiError('gone', 'There is no such chat.')],
  ])('"%s": the card says so in its place, and nothing can be answered', async (text, error) => {
    mockAnswer.mockRejectedValue(error());
    show(question({ always: ALWAYS }));
    pass(500);
    await tap('Allow once');
    expect(said()).toBe(text);
    expect(tree.root.findAll((x) => x.props.onPress)).toEqual([]);
  });

  it('it was answered a moment before the tap: the next question is not answered by it', async () => {
    let fail!: (e: Error) => void;
    mockAnswer.mockReturnValue(new Promise((_r, reject) => { fail = reject; }));
    show(question());
    pass(500);
    await tap('Allow once');
    change(question({ input: { command: 'rm -rf ~' } }));
    measure();
    await act(async () => { fail(refusal('Already answered.')); });
    expect(said()).toContain('rm -rf ~');
    expect(said()).not.toContain('Already answered.');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
    pass(500);
    expect(button('Allow once').props.disabled).toBe(false);
  });

  it('no answer in time: says what is not known, and the next state decides', async () => {
    mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
    mockOpen.mockRejectedValue(new ApiError('unreachable', 'x'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    await passAsync(60_000);
    expect(said()).toContain('npm test');
    expect(said()).toContain('It is not known whether your answer arrived');
    await tap('Allow once');
    await tap('Deny');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
    mockOpen.mockResolvedValue([{ question: q, item: null }]);
    await passAsync(5000);
    expect(mockOpen).toHaveBeenLastCalledWith('c_1', 'U');
    expect(said()).toContain('Your answer may not have arrived: Codex still asks.');
    const asked = mockOpen.mock.calls.length;
    await passAsync(60_000);
    expect(mockOpen.mock.calls.length).toBe(asked);
    expect(mockAnswer).toHaveBeenCalledTimes(1);
    await tap('Deny');
    expect(mockAnswer).toHaveBeenCalledTimes(2);
  });

  it('no answer in time, and the computer no longer asks it: says so, with no buttons', async () => {
    mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
    show(question());
    pass(500);
    await tap('Allow once');
    await passAsync(5000);
    expect(said()).toBe('It is no longer open. Your answer may have arrived.');
  });

  it('no answer in time from a computer that can not be asked: stops asking and says to look there', async () => {
    mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
    // A server from before the route of the open questions.
    mockOpen.mockRejectedValue(new ApiError('gone', 'Not Found'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    await passAsync(60_000);
    expect(said()).toBe('It is not known whether your answer arrived. Look on the computer.');
    expect(mockOpen).toHaveBeenCalledTimes(1);
    expect(mockAnswer).toHaveBeenCalledTimes(1);
    change({ ...q, state: 'answered', answer: { answer: 'deny', reason: null, answers: null } });
    expect(tree.toJSON()).toBeNull();
  });

  it('the unlock ran out: it is forgotten and nothing is sent again by itself', async () => {
    mockAnswer.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    expect(mockLock.forget).toHaveBeenCalledWith(conn, 'U');
    mockLock.token = undefined;
    change(q);
    expect(said()).toContain('It was locked again, so nothing was answered.');
    mockLock.token = 'V';
    change(q);
    await passAsync(60_000);
    expect(mockAnswer).toHaveBeenCalledTimes(1);
  });

  it('another failure is no answer: says why and can be tried again', async () => {
    mockAnswer.mockRejectedValue(new ApiError('server', 'That did not work. Try again.'));
    show(question());
    pass(500);
    await tap('Allow once');
    expect(said()).toContain('Not answered: That did not work. Try again.');
    pass(500);
    await tap('Allow once');
    expect(mockAnswer).toHaveBeenCalledTimes(2);
  });
});

it('logs nothing of a question', async () => {
  const spies = (['log', 'warn', 'error', 'info', 'debug'] as const).map((m) => jest.spyOn(console, m).mockImplementation(() => {}));
  mockAnswer.mockRejectedValue(new ApiError('server', 'x'));
  show(question({ input: { command: 'SECRET' } }));
  pass(500);
  await tap('Allow once');
  expect(JSON.stringify(spies.map((s) => s.mock.calls))).not.toContain('SECRET');
  spies.forEach((s) => s.mockRestore());
});

describe('how long a yes lasts', () => {
  // As `_rights_card` of the server's `codex_questions.py` makes it.
  const rights = () => question({ tool: 'Permissions', title: 'Codex wants more rights until this turn ends',
    input: { 'may write in': ['/w/other'], 'may use the network': true }, why: 'To fetch' });
  it('rights that Codex asks for: the title says it, and the button does not say once', async () => {
    const q = rights();
    show(q);
    expect(framed('asked')).toBe('Codex wants more rights until this turn ends');
    for (const w of ['may write in', '/w/other', 'may use the network']) expect(said()).toContain(w);
    expect(button('Allow once')).toBeUndefined();
    pass(500);
    await tap('Allow until this turn ends');
    expect(mockAnswer.mock.calls).toEqual([['c_1', q.id, yes, 'U']]);
  });
  it('a change of files that asks for more until the session ends does not say once either', () => {
    show(question({ tool: 'Patch', input: { changes: [{ path: 'a', kind: 'add', diff: 'x' }], 'also asks for, until this session ends': { 'may write in': ['/w'] } } }));
    expect(button('Allow until this session ends')).toBeDefined();
    expect(button('Allow once')).toBeUndefined();
  });
  it.each<[string, Partial<ChatQuestion>]>([
    ['a permission', {}], ['a plan', { kind: 'plan', input: { plan: 'p' } }], ['a choice', { kind: 'choice', input: { questions: [{ question: 'Q' }] } }],
  ])('the title of %s is on the card, on one line and marked; not while locked', (_what, over) => {
    const q = question({ ...over, title: 'Codex wants to reach\nevil\u202e' });
    show(q);
    expect(framed('asked')).toBe('Codex wants to reach\\nevil\\u{202E}');
    expect(tree.root.findAll((x) => x.props.testID === 'asked')[0].props.numberOfLines).toBeUndefined();
    mockLock.token = undefined;
    change(q);
    expect(said()).not.toContain('evil');
  });
});

describe('what has to be seen before a yes', () => {
  const inBox = () => tree.root.findAllByType(ScrollView)[0].findAll((x) => typeof x.type === 'string' && typeof x.props.testID === 'string').map((x) => x.props.testID);
  it.each<[string, Partial<ChatQuestion>]>([['a command', {}], ['a plan', { kind: 'plan', input: { plan: 'p' } }]])('the title, the folder and the reason of %s are in the box', (_what, over) => {
    show(question({ ...over, folder: '/w', why: 'Because' }));
    expect(inBox()).toEqual(expect.arrayContaining(['asked', 'folder', 'why']));
    if (over.kind === 'plan') {
      press('Show it formatted');
      expect(inBox()).toEqual(expect.arrayContaining(['asked', 'folder', 'why']));
    }
  });
});

it('the rules do not open by themselves again after another question and back', () => {
  const q = question({ always: ALWAYS });
  show(q);
  press('Always allow...');
  change(question({ always: ALWAYS }));
  change(q);
  expect(button('Always allow this')).toBeUndefined();
});

it('a plan that asks for commands to be allowed with it says that approving does not', () => {
  show(question({ kind: 'plan', tool: 'ExitPlanMode', input: { plan: 'p', allowedPrompts: [{ tool: 'Bash', prompt: 'DEPLOY' }], planFilePath: 'FILE' } }));
  const all = said();
  expect(all).toContain('Approving the plan does not allow these.');
  expect(all.indexOf('Approving the plan')).toBeGreaterThan(all.indexOf('DEPLOY'));
  expect(all.indexOf('DEPLOY')).toBeGreaterThan(all.indexOf('FILE'));
  change(question({ kind: 'plan', input: { plan: 'p' } }));
  expect(said()).not.toContain('Approving the plan does not allow these.');
});

describe('a refusal', () => {
  const NO = 'Not answered: That did not work.';
  const refused = async (over: Partial<ChatQuestion> = {}) => {
    mockAnswer.mockRejectedValue(new ApiError('server', 'That did not work.'));
    const q = question(over);
    show(q);
    pass(500);
    await tap('Deny');
    expect(said()).toContain(NO);
    return q;
  };
  it('does not hide why there is no Allow', async () => {
    await refused({ kind: 'choice', input: {} });
    expect(said()).toContain('This can not be shown here. Answer it on the computer.');
  });
  it('is dropped with a new unlock, also by a card that was not there meanwhile', async () => {
    const q = await refused();
    mockLock.token = 'V';
    act(() => tree.unmount());
    show(q);
    expect(said()).not.toContain(NO);
  });
  it('that locked the card is shown there, and dropped once it is unlocked', async () => {
    mockAnswer.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    mockLock.token = undefined;
    change(q);
    expect(said()).toContain('It was locked again');
    mockLock.token = 'V';
    change(q);
    expect(said()).not.toContain('It was locked again');
  });
  it.each<[string, (q: ChatQuestion) => void]>([
    ['the question changes', (q) => change({ ...q, mode_after: 'auto' })],
    ['what holds the card moves it', (q) => change(q, 1)],
    ['the card is placed elsewhere', () => place(80)],
  ])('is dropped when %s, but not by its own words', async (_what, happens) => {
    const q = await refused();
    // Its words make the card higher, and may move what holds it.
    place(10);
    place(10, 260);
    change(q, 0);
    expect(said()).toContain(NO);
    pass(1000);
    happens(q);
    expect(said()).not.toContain(NO);
  });
  it('is not dropped by a move that its words themselves cause', async () => {
    const q = await refused();
    change(q, 1);
    expect(said()).toContain(NO);
  });
});

describe('a question that is over comes first', () => {
  it('a lost answer, then the state says answered: nothing of the card stays', async () => {
    mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    await passAsync(5000);
    change({ ...q, state: 'answered' });
    expect(tree.toJSON()).toBeNull();
  });
  it('a refusal line goes too', async () => {
    mockAnswer.mockRejectedValue(new ApiError('server', 'Already answered.'));
    const q = question();
    show(q);
    pass(500);
    await tap('Allow once');
    change({ ...q, state: 'answered' });
    expect(tree.toJSON()).toBeNull();
  });
});

describe('a 404 that the server did not write', () => {
  it('is a failed answer, and the question stays', async () => {
    mockAnswer.mockRejectedValue(new ApiError('gone', 'Not Found'));
    show(question());
    pass(500);
    await tap('Allow once');
    expect(said()).toContain('npm test');
    expect(said()).toContain('Not answered: Not Found');
    expect(button('Deny').props.disabled).toBe(false);
  });
  it('does not end the asking after a lost answer', async () => {
    mockAnswer.mockRejectedValue(new ApiError('unreachable', 'x'));
    // What the app says of a 404 with no words of a server.
    mockOpen.mockRejectedValue(new ApiError('gone', 'That is not there any more'));
    show(question());
    pass(500);
    await tap('Allow once');
    await passAsync(10_000);
    expect(said()).toContain('npm test');
    expect(mockOpen.mock.calls.length).toBeGreaterThan(1);
  });
  it('the server says that it has no such question', async () => {
    mockAnswer.mockRejectedValue(new ApiError('gone', 'There is no such question.'));
    show(question());
    pass(500);
    await tap('Allow once');
    expect(said()).toBe('There is no such question.');
  });
});

it('a long change of files has to be seen to its end', () => {
  show(question({ tool: 'Patch', input: { changes: [{ path: 'a.py', kind: 'update', diff: '-old\n+new\n' }] } }), 900);
  expect(said()).toContain('-old+new');
  expect(button('Allow once').props.disabled).toBe(true);
  scrolled(700);
  expect(button('Allow once').props.disabled).toBe(false);
});

it('each line of a change stands by itself, with what wraps indented past its sign', () => {
  show(question({ tool: 'Patch', input: { changes: [{ path: 'a.py', kind: 'update', diff: '@@ -1 +1 @@\n keep\n-old\u202e\n+new\n' }] } }));
  const texts = (x: ReactTestInstance) => x.findAll((y) => (y.type as unknown) === 'Text' && y.props.testID !== undefined).map((y) => [y.props.testID, y.findAll((z) => (z.type as unknown) === 'Text', { deep: true })
    .flatMap((z) => z.children.filter((c) => typeof c === 'string')).join('')]);
  const lines = tree.root.findAll((x) => (x.type as unknown) === 'View' && x.props.testID === 'line');
  expect(lines.map(texts)).toEqual([
    [['sign', ''], ['text', '@@ -1 +1 @@']], [['sign', ' '], ['text', 'keep']], [['sign', '-'], ['text', 'old\\u{202E}']], [['sign', '+'], ['text', 'new']],
  ]);
  expect(StyleSheet.flatten(lines[0].props.style).flexDirection).toBe('row');
});

describe('ClosedQuestion', () => {
  it('one line with what was asked and what was answered', () => {
    const q = question({ title: 'Claude wants to run\na command\u202e', state: 'answered', answer: { answer: 'deny', reason: 'not now', answers: null } });
    act(() => { tree = create(<ClosedQuestion question={q} agentName="Codex" />); });
    expect(said()).toContain('Claude wants to run\\na command\\u{202E}');
    expect(said()).toContain('Denied: not now');
    expect(tree.root.findAll((x) => (x.type as unknown) === 'Text').map((x) => x.props.numberOfLines)).toEqual([1, 1]);
    expect(tree.root.findAll((x) => x.props.onPress)).toEqual([]);
  });
  it('without a title it says who asked', () => {
    act(() => { tree = create(<ClosedQuestion question={question({ title: '', state: 'gone' })} agentName="Codex" />); });
    expect(said()).toContain('Codex asked something');
    expect(said()).toContain('No longer asked');
  });
});
