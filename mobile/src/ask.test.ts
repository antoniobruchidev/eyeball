import type { InboxItem, Question } from './api';
import { answersOf, askOf, cardOf, overItems, readAsks, sawEnd, STILL_MS, tapCounts, type Picked } from './ask';

const q = (over: Partial<Question> = {}): Question => ({
  id: 'q1', tool: 'Bash', input: { command: 'npm test' }, cut: false, answerable: true, hidden: false, at: '2026-12-23T12:00:00+00:00', ...over,
});

describe('askOf: what Claude wants, with nothing left out', () => {
  it('a command, its description apart, and every other field', () => {
    expect(askOf('Bash', { command: 'npm test', description: 'Runs the tests' })).toEqual({ kind: 'command', command: 'npm test', description: 'Runs the tests', more: [], allow: true });
    expect(askOf('Bash', { command: 'x', dangerouslyDisableSandbox: true, timeout: 5 })).toMatchObject({
      kind: 'command', description: null, more: [{ name: 'dangerouslyDisableSandbox', text: 'true' }, { name: 'timeout', text: '5' }],
    });
  });
  it('a change to a file, and a new file', () => {
    expect(askOf('Edit', { file_path: '/a', old_string: 'x', new_string: 'y', replace_all: false })).toEqual({ kind: 'change', file: '/a', before: 'x', after: 'y', more: [], allow: true });
    expect(askOf('Edit', { file_path: '/a', old_string: 'x', new_string: '', replace_all: true })).toMatchObject({ more: [{ name: 'replace_all', text: 'true' }] });
    expect(askOf('Write', { file_path: '/a', content: 'hello' })).toEqual({ kind: 'write', file: '/a', content: 'hello', more: [], allow: true });
  });
  it('anything else by the names of its fields, whatever is in them', () => {
    expect(askOf('mcp__db__drop', { table: 'users', opts: { force: true } })).toEqual({
      kind: 'fields', fields: [{ name: 'table', text: 'users' }, { name: 'opts', text: '{\n  "force": true\n}' }], allow: true,
    });
    expect(askOf('mcp__db__list', {})).toEqual({ kind: 'fields', fields: [], allow: true });
  });
  it.each([['Bash', { command: 5 }], ['Bash', { cmd: 'x' }], ['Edit', { file_path: '/a', old_string: 'x' }], ['Write', { file_path: '/a', content: null }]])(
    'a shape that is not known falls to the plain fields: %s %j', (tool, input) => {
      const ask = askOf(tool, input);
      expect(ask).toMatchObject({ kind: 'fields', allow: true });
      expect(ask.kind === 'fields' && ask.fields.map((f) => f.name)).toEqual(Object.keys(input));
    });
  it('a plan, with what it asks to be allowed besides', () => {
    expect(askOf('ExitPlanMode', { plan: '# Do it', allowedPrompts: [{ tool: 'Bash', prompt: 'deploy' }] })).toMatchObject({
      kind: 'plan', plan: '# Do it', more: [{ name: 'allowedPrompts' }], allow: true,
    });
    // Nobody approves a plan that is not there to be read.
    expect(askOf('ExitPlanMode', {})).toEqual({ kind: 'fields', fields: [], allow: false });
  });
  const options = [{ label: 'Blue', description: 'Calm' }, { label: 'Red' }];
  it('options, single and several', () => {
    expect(askOf('AskUserQuestion', { questions: [{ question: 'Which?', header: 'Colour', multiSelect: true, options }] })).toEqual({
      kind: 'options', allow: true,
      questions: [{ question: 'Which?', header: 'Colour', several: true, options: [{ label: 'Blue', description: 'Calm', preview: '' }, { label: 'Red', description: '', preview: '' }] }],
    });
  });
  it.each([[{}], [{ questions: [] }], [{ questions: ['x'] }], [{ questions: [{ question: 'a', options: 'b' }] }], [{ questions: [{ question: 'a', options: [{}] }] }],
    [{ questions: [{ question: 'same', options }, { question: 'same', options }] }]])('options that cannot be shown are not answered here: %j', (input) => {
    expect(askOf('AskUserQuestion', input)).toMatchObject({ kind: 'fields', allow: false });
  });
});

describe('answersOf', () => {
  const ask = askOf('AskUserQuestion', { questions: [
    { question: 'Which?', multiSelect: true, options: [{ label: 'Blue' }, { label: 'Red' }] }, { question: 'When?', options: [{ label: 'Now' }] },
  ] });
  const questions = ask.kind === 'options' ? ask.questions : [];
  const p = (picked: number[], own = false, text = ''): Picked => ({ picked, own, text });
  it('is there only once every question has its answer', () => {
    expect(answersOf(questions, [])).toBeNull();
    expect(answersOf(questions, [p([0]), p([])])).toBeNull();
    expect(answersOf(questions, [p([0]), p([], true, '  ')])).toBeNull();
    expect(answersOf(questions, [p([1, 0]), p([0])])).toEqual({ 'Which?': 'Blue, Red', 'When?': 'Now' });
  });
  it('takes own words, beside choices where several are allowed', () => {
    expect(answersOf(questions, [p([0], true, ' green '), p([], true, 'tomorrow')])).toEqual({ 'Which?': 'Blue, green', 'When?': 'tomorrow' });
    // Words left behind when an option was chosen instead do not count.
    expect(answersOf(questions, [p([0], false, 'green'), p([0])])).toEqual({ 'Which?': 'Blue', 'When?': 'Now' });
  });
});

describe('cardOf: what the card allows', () => {
  const at = { unlocked: true, given: undefined, readAt: 1000 };
  it('locked: nothing but the way to unlock, even if the input is still known', () => {
    expect(cardOf(q(), { ...at, unlocked: false })).toEqual({ kind: 'locked', note: null });
  });
  it('unlocked but not read since: no buttons yet', () => {
    expect(cardOf(q({ input: null }), at)).toEqual({ kind: 'loading' });
  });
  it('open: both answers', () => {
    expect(cardOf(q(), at)).toMatchObject({ kind: 'open', allow: true, deny: true, busy: false, note: null, terminal: false });
  });
  it('too long to show: only Deny', () => {
    const card = cardOf(q({ cut: true }), at);
    expect(card).toMatchObject({ allow: false, deny: true, terminal: true });
    expect(card).toMatchObject({ note: 'Too long to show here: this is only a part of it. Allow it in the terminal.' });
  });
  it('nobody waits for the answer: neither', () => {
    expect(cardOf(q({ answerable: false }), at)).toMatchObject({ allow: false, deny: false, terminal: true, note: 'Only in the terminal now.' });
  });
  it('options that cannot be shown: only Deny', () => {
    expect(cardOf(q({ tool: 'AskUserQuestion', input: {} }), at)).toMatchObject({ allow: false, deny: true, terminal: true });
  });
  it('while an answer is on its way: disabled', () => {
    expect(cardOf(q(), { ...at, given: { kind: 'sending' } })).toMatchObject({ allow: false, deny: false, busy: true });
  });
  it('answered: gone, until something read later says that it is still there', () => {
    const given = { kind: 'answered', at: 2000 } as const;
    expect(cardOf(q(), { ...at, given })).toEqual({ kind: 'gone' });
    expect(cardOf(q(), { ...at, given: { kind: 'refused', at: 2000, reason: 'already_answered', text: 'Already answered.' } })).toEqual({ kind: 'gone' });
    expect(cardOf(q({ answerable: false }), { ...at, given, readAt: 2001 })).toMatchObject({ kind: 'open', allow: false, note: 'Only in the terminal now.' });
  });
  it('no answer in time: not known, and no second try before the computer was asked', () => {
    const given = { kind: 'unknown', at: 2000 } as const;
    expect(cardOf(q(), { ...at, given })).toMatchObject({ allow: false, deny: false, busy: false, note: 'It is not known whether your answer arrived. Asking the computer…' });
    expect(cardOf(q(), { ...at, given, readAt: 2001 })).toMatchObject({ allow: true, deny: true, note: 'Your answer may not have arrived: Claude still asks.' });
  });
  it('refused: says why, and holds until the computer was asked again', () => {
    const only = { kind: 'refused', at: 2000, reason: 'terminal_only', text: 'Only in the terminal now.' } as const;
    expect(cardOf(q(), { ...at, given: only })).toMatchObject({ allow: false, deny: false, terminal: true, note: only.text });
    const other = { kind: 'refused', at: 2000, reason: null, text: 'Not sent: no.' } as const;
    expect(cardOf(q(), { ...at, given: other })).toMatchObject({ allow: true, deny: true, note: other.text });
    expect(cardOf(q(), { ...at, unlocked: false, given: other })).toEqual({ kind: 'locked', note: other.text });
  });
});

describe('tapCounts: a tap is for what the finger went down on', () => {
  const now = { key: 'q1 open', stillSince: 1000 };
  it('only after the card stood still for a moment', () => {
    expect(tapCounts({ key: 'q1 open', at: 1000 + STILL_MS - 1 }, now)).toBe(false);
    expect(tapCounts({ key: 'q1 open', at: 1000 + STILL_MS }, now)).toBe(true);
  });
  it('not if the card became another, or moved, under the finger', () => {
    expect(tapCounts({ key: 'q0 open', at: 9000 }, now)).toBe(false);
    expect(tapCounts({ key: 'q1 open', at: 9000 }, { ...now, stillSince: 9100 })).toBe(false);
  });
});

it('sawEnd: all of it has been on the screen', () => {
  expect(sawEnd({ view: 0, content: 0, offset: 0 })).toBe(false);
  expect(sawEnd({ view: 200, content: 180, offset: 0 })).toBe(true);
  expect(sawEnd({ view: 200, content: 900, offset: 0 })).toBe(false);
  expect(sawEnd({ view: 200, content: 900, offset: 699 })).toBe(true);
});

describe('the notices in the inbox and the questions they are of', () => {
  const T = Date.parse('2026-12-23T12:00:00Z');
  const item = (id: string, ms: number): InboxItem => ({ id, kind: 'permission', session_id: 's', created_at: new Date(T + ms).toISOString(), first_line: '', message: 'x', path: null, checkout: null, reason: null, is_dir: false });
  const asked = (id: string, ms: number, over: Partial<Question> = {}) => q({ id, at: new Date(T + ms).toISOString(), ...over });
  it('each notice goes with the question asked at that time', () => {
    const r = readAsks(undefined, [asked('q1', 0), asked('q2', 4000)], [item('p2', 4100), item('p1', 90)], 1);
    expect(r.of).toEqual({ p1: 'q1', p2: 'q2' });
  });
  it('a late notice of something else goes with none', () => {
    expect(readAsks(undefined, [asked('q1', 0)], [item('p', 60_000)], 1).of).toEqual({});
  });
  it('is over once its question has been gone for some seconds, not at once: it may come back', () => {
    const items = [item('p1', 90)];
    const a = readAsks(undefined, [asked('q1', 0)], items, 1000);
    const b = readAsks(a, [], items, 2000);
    expect(b.of).toEqual({ p1: 'q1' });
    expect(overItems(b)).toEqual([]);
    expect(overItems(readAsks(b, [asked('q1', 0, { answerable: false })], items, 9000))).toEqual([]);
    expect(overItems(readAsks(b, [], items, 9000))).toEqual(['p1']);
  });
  it('a notice that the inbox brings after its question was answered is known all the same', () => {
    const a = readAsks(undefined, [asked('q1', 0)], [], 1000);
    const b = readAsks(a, [], [], 2000);
    const c = readAsks(b, [], [item('p1', 90)], 3000);
    expect(c.of).toEqual({ p1: 'q1' });
    expect(overItems(readAsks(c, [], [item('p1', 90)], 9000))).toEqual(['p1']);
  });
  it('an answer that arrives late does not undo a newer one', () => {
    const a = readAsks(undefined, [], [], 5000);
    expect(readAsks(a, [asked('q1', 0)], [], 4000)).toBe(a);
  });
});
