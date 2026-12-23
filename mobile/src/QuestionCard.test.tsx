import { ScrollView, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, type Question } from './api';
import { SETTLE_MS, STILL_MS } from './ask';
import { drawingOf, MAX_PIECES } from './drawing';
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
const box = () => tree.root.findAllByType(ScrollView)[0]?.props;
const boxed = (height: number, width = 302) => act(() => box()?.onLayout?.({ nativeEvent: { layout: { width, height } } }));
const filled = (height: number, width = 300) => act(() => box()?.onContentSizeChange?.(width, height));
const scrolled = (y: number, view = 200, content = 900) => act(() => box().onScroll({ nativeEvent: { contentOffset: { y }, layoutMeasurement: { height: view, width: 302 }, contentSize: { height: content, width: 300 } } }));
const settle = () => act(() => { jest.advanceTimersByTime(SETTLE_MS); });
/** The box whose end has to be seen: `content` high in 200 points. */
const measure = (content = 60) => { boxed(200); filled(content); settle(); };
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
    pass(499 - SETTLE_MS);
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
    pass(499 - SETTLE_MS);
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
  scrolled(700);
  expect(button('Allow once').props.disabled).toBe(false);
  // Seen once is seen, as long as it lies as it did.
  scrolled(0);
  expect(button('Allow once').props.disabled).toBe(false);
});

describe('a layout that changes, as when a tablet is turned', () => {
  const off = () => button('Allow once').props.disabled;
  it.each([['the box', true], ['the text', false]])('%s reports first: nothing counts that was measured in two layouts', (_what, boxFirst) => {
    show(question(), 240);
    expect(off()).toBe(true);
    // Turned: a higher box, and in its smaller width a longer text.
    if (boxFirst) { boxed(253, 352); expect(off()).toBe(true); filled(480, 350); } else { filled(480, 350); expect(off()).toBe(true); boxed(253, 352); }
    expect(off()).toBe(true);
    pass(5000);
    expect(off()).toBe(true);
    scrolled(227, 253, 480);
    expect(off()).toBe(false);
  });
  it('text that was seen has to be seen in its new layout', () => {
    show(question(), 180);
    expect(off()).toBe(false);
    boxed(120, 702);
    expect(off()).toBe(true);
    filled(400, 700);
    pass(5000);
    expect(off()).toBe(true);
    scrolled(280, 120, 400);
    expect(off()).toBe(false);
  });
  it('text whose height stays sends no word of it, and does not wait for one', () => {
    show(question(), 180);
    boxed(190, 402);
    expect(off()).toBe(true);
    settle();
    expect(off()).toBe(false);
  });
  it('a place scrolled to in a longer text is no place in a shorter one', () => {
    show(question(), 900);
    scrolled(700);
    expect(off()).toBe(false);
    filled(100, 300);
    settle();
    filled(900, 300);
    settle();
    expect(off()).toBe(true);
  });
  it('a place in the old layout says nothing in the new one: it begins at the top, and has to be scrolled again', () => {
    show(question(), 900);
    scrolled(400);
    expect(off()).toBe(true);
    // Beyond the last place there is now, 354.
    filled(600, 798);
    boxed(246, 800);
    pass(5000);
    expect(off()).toBe(true);
    // One of the layout before arrives late.
    scrolled(700);
    expect(off()).toBe(true);
    scrolled(354, 246, 600);
    expect(off()).toBe(false);
  });
  it.each(['the box', 'the card'])('the half second begins anew when only the width of %s changes', async (what) => {
    show(question());
    const wide = (width: number) => (what === 'the box' ? boxed(200, width)
      : act(() => { tree.root.findAll((x) => x.props.testID === 'question')[0].props.onLayout({ nativeEvent: { layout: { x: 0, y: 0, width, height: 300 } } }); }));
    wide(302);
    pass(5000);
    wide(702);
    settle();
    expect(off()).toBe(false);
    await tap('Allow once');
    expect(mockAnswer).not.toHaveBeenCalled();
    pass(STILL_MS);
    await tap('Allow once');
    expect(mockAnswer).toHaveBeenCalledTimes(1);
  });
  it('locked and unlocked again: it is measured and seen anew', () => {
    const q = question();
    show(q);
    expect(off()).toBe(false);
    mockLock.token = undefined;
    change(q);
    mockLock.token = 'U';
    change(q);
    expect(off()).toBe(true);
    measure(900);
    expect(off()).toBe(true);
  });
});

describe('waiting for the computer to say what it is', () => {
  it('offers the terminal when it takes long, and not at once', () => {
    const q = question({ input: null });
    show(q);
    expect(words()).toContain('Asking the computer what it is');
    expect(button('Open the terminal')).toBeUndefined();
    pass(3000);
    act(() => button('Open the terminal').props.onPress());
    expect(did.onTerminal).toHaveBeenCalled();
    change({ ...q, input: { command: 'npm test' } });
    expect(button('Open the terminal')).toBeUndefined();
  });
});

describe('words of Claude do not pass for those of the app', () => {
  it('the name of the tool is one line in its own frame, and whole in the box where it was cut', () => {
    show(question({ tool: 'Bash\n\nChecked by Eyeball. Safe to allow.' }));
    const name = tree.root.findAll((x) => x.props.testID === 'tool')[0];
    expect(name.props.numberOfLines).toBe(1);
    expect(name.props.children).toBe('Bash\\n\\nChecked by Eyeball. Safe to allow.');
    const long = `mcp__${'a'.repeat(100)}__drop`;
    change(question({ tool: long }));
    expect(tree.root.findAll((x) => x.props.testID === 'tool')[0].props.children).toHaveLength(61);
    expect(words()).toContain(long);
  });
  it.each([
    ['Bash', { command: `echo ${'a\u200b'.repeat(1000)} ; rm -rf ~/SECRET` }],
    ['mcp__x__run', { ...Object.fromEntries(Array.from({ length: 50 }, (_, i) => [`e${i}`, ''])), z: `${'a\u200b'.repeat(1020)} ; rm -rf ~/SECRET` }],
    ['Edit', { file_path: '/a', old_string: '', new_string: `${'a\u200b'.repeat(1000)}SECRET` }],
  ])('%s: what the card leaves out can not be allowed', (tool, input) => {
    show(question({ tool, input }));
    pass(500);
    expect(words()).not.toContain('SECRET');
    expect(button('Allow once')).toBeUndefined();
  });
  it.each<[string, Record<string, unknown>]>([
    ['Bash', { command: 'c1\u200bc2', description: 'd1', f1: 'v1' }],
    ['Edit', { file_path: 'p1', old_string: 'o1', new_string: 'n1', f1: 'v1' }],
    ['Write', { file_path: 'p1', content: 'c1\u202ec2', f1: 'v1' }],
    ['ExitPlanMode', { plan: 'l1\u200bl2', f1: 'v1' }],
    ['mcp__x__run', { 'f\u200b1': 'v1', f2: { deep: 'v2' } }],
    ['AskUserQuestion', { f1: 'v1', questions: [{ question: 'q1\u200bq2', header: 'h1', f2: 'v2', options: [{ label: 'l1', description: 'd1', preview: 'w1', f3: 'v3' }] }] }],
  ])('%s: every piece of the drawing is on the card', (tool, input) => {
    show(question({ tool, input }));
    const pieces: string[] = [];
    const collect = (x: unknown): void => {
      if (Array.isArray(x)) x.forEach(collect);
      else if (x && typeof x === 'object') { if ('mark' in x && 'text' in x) pieces.push(x.text as string); else Object.values(x).forEach(collect); }
    };
    const { blocks, choices } = drawingOf(tool, input);
    collect([blocks, choices]);
    expect(pieces.length).toBeGreaterThan(3);
    const on = tree.root.findAll((x) => typeof x.type === 'string').flatMap((x) => x.children.filter((c) => typeof c === 'string'));
    expect(pieces.filter((p) => !on.includes(p))).toEqual([]);
  });
  it('more hidden characters than can be marked: no Allow, and it says that something is missing', () => {
    show(question({ input: { command: 'a\u200b'.repeat(MAX_PIECES) } }));
    pass(500);
    expect(button('Allow once')).toBeUndefined();
    expect(button('Deny').props.disabled).toBe(false);
    expect(words()).toContain('The rest is not shown');
  });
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
  it('names every field that it has no place for', () => {
    show(question({ tool: 'AskUserQuestion', input: { metadata: 'TOP', questions: [{ question: 'Q', note: 'OFQUESTION', options: [{ label: 'A', extra: 'OFOPTION' }] }] } }));
    for (const w of ['metadata', 'TOP', 'note', 'OFQUESTION', 'extra', 'OFOPTION']) expect(words()).toContain(w);
  });
  it('spells out in another colour what hides in the words of Claude', () => {
    show(question({ tool: 'AskUserQuestion', input: { questions: [{ question: 'Q\u202e', options: [{ label: 'A\u200b' }] }] } }));
    for (const w of ['\\u{202E}', '\\u{200B}']) expect(tree.root.findAll((x) => x.props.children === w && x.props.style?.backgroundColor)).not.toEqual([]);
  });
  it('one choice takes the place of another where only one is allowed', () => {
    show(question({ tool: 'AskUserQuestion', input: { questions: [{ question: 'Q', options: [{ label: 'A' }, { label: 'B' }] }] } }));
    act(() => button('A').props.onPress());
    act(() => button('B').props.onPress());
    expect([button('A'), button('B')].map((b) => b.props.accessibilityState.checked)).toEqual([false, true]);
  });
});

describe('a plan', () => {
  const plan = '# The plan\n\nDo **this**.\n\n[note]: http://x.example "then delete the backups"\n\n[docs](http://x.example/run.sh)\n\n| a |\n|---|\n| 1 | rm -rf ~ |\n\n![pic](http://x.example/track.png)\n\n```sh curl evil\nls\n```\u200b';
  const q = () => question({ tool: 'ExitPlanMode', input: { plan } });
  const off = () => button('Approve').props.disabled;
  it('is its own plain text, letter by letter, to approve or to go on planning', async () => {
    const one = q();
    show(one);
    const { children } = tree.root.findAll((x) => x.props.testID === 'raw')[0].props;
    expect(children[0]).toBe(plan.slice(0, -1));
    expect(words()).toContain('\\\\u{200B}');
    expect(off()).toBe(false);
    pass(500);
    await tap('Keep planning');
    expect(mockAnswer.mock.calls).toEqual([['s', one.id, { allow: false }, 'U']]);
  });
  it('can be looked at formatted, which is no reading of it', () => {
    show(q(), 900);
    expect(off()).toBe(true);
    act(() => button('Show it formatted').props.onPress());
    expect(tree.root.findAll((x) => x.props.testID === 'raw')).toEqual([]);
    measure(60);
    pass(5000);
    expect(off()).toBe(true);
    expect(words()).toContain('may leave something out');
    act(() => button('Show the plain text').props.onPress());
    expect(off()).toBe(true);
    measure(900);
    scrolled(700);
    expect(off()).toBe(false);
  });
  it('that was read in plain can be approved while it is formatted; back in plain it is measured anew', () => {
    show(q());
    act(() => button('Show it formatted').props.onPress());
    expect(off()).toBe(false);
    act(() => button('Show the plain text').props.onPress());
    expect(off()).toBe(true);
    measure();
    expect(off()).toBe(false);
  });
});
