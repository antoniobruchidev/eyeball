import type { InboxItem, Question } from './api';
import { answersOf, askOf, cardOf, MAX_MARKS, measured, overItems, readAsks, sawEnd, STILL_MS, tapCounts, toolName, unreadable, type Picked } from './ask';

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
      questions: [{ question: 'Which?', header: 'Colour', several: true, more: [], options: [{ label: 'Blue', description: 'Calm', preview: '', more: [] }, { label: 'Red', description: '', preview: '', more: [] }] }],
      more: [],
    });
  });
  it('options: what the card has no place for is listed by name, also a known name with something odd in it', () => {
    expect(askOf('AskUserQuestion', { metadata: { a: 1 }, questions: [{ question: 'Q', header: 5, multiSelect: 'yes', note: 'n', options: [{ label: 'A', description: ['d'], extra: 'e' }] }] })).toEqual({
      kind: 'options', allow: true, more: [{ name: 'metadata', text: '{\n  "a": 1\n}' }],
      questions: [{ question: 'Q', header: '', several: false, more: [{ name: 'header', text: '5' }, { name: 'multiSelect', text: 'yes' }, { name: 'note', text: 'n' }],
        options: [{ label: 'A', description: '', preview: '', more: [{ name: 'description', text: '[\n  "d"\n]' }, { name: 'extra', text: 'e' }] }] }],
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
  it('more hidden characters than can be marked: only Deny', () => {
    expect(cardOf(q(), { ...at, unreadable: true })).toMatchObject({ allow: false, deny: true, terminal: true, note: 'Too many hidden characters to show here. Deny it, or answer it in the terminal.' });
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

describe('measured: a new layout makes what was measured before worth nothing', () => {
  const was = { view: 120, content: 240, offset: 120 };
  it('scrolling alone changes no layout, nor does half a point', () => {
    expect(measured(was, { offset: 60 })).toEqual({ box: { ...was, offset: 60 }, changed: false });
    expect(measured(was, { view: 120.4, content: 239.7 }).changed).toBe(false);
  });
  it('another height, width or content does', () => {
    expect(measured(was, { view: 253 }).changed).toBe(true);
    expect(measured(was, { content: 480 }).changed).toBe(true);
    expect(measured({ ...was, width: 700 }, { width: 350 }).changed).toBe(true);
  });
});

it('toolName: one line, spelled out, and cut in the open', () => {
  expect(toolName('Bash')).toEqual({ text: 'Bash', whole: true });
  expect(toolName('Bash\n\nChecked by Eyeball.')).toEqual({ text: 'Bash\\n\\nChecked by Eyeball.', whole: true });
  expect(toolName('a\tb\u202ec')).toEqual({ text: 'a\\tb\\u{202E}c', whole: true });
  expect(toolName('x'.repeat(500))).toEqual({ text: `${'x'.repeat(60)}…`, whole: false });
  expect(toolName(`a${' '.repeat(90)}Safe`).text).toBe('a[90 spaces]Safe');
});

it('unreadable: a text of more hidden characters than are marked one by one', () => {
  const of = (command: string) => unreadable(askOf('Bash', { command }));
  expect(of('a\u200b'.repeat(MAX_MARKS / 2 - 1))).toBe(false);
  expect(of('a\u200b'.repeat(MAX_MARKS))).toBe(true);
  expect(unreadable(askOf('AskUserQuestion', { questions: [{ question: 'a\u200b'.repeat(MAX_MARKS), options: [{ label: 'A' }] }] }))).toBe(true);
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
  const reached = { p1: 500, p2: 500 };
  it('is over once no question has been open for some seconds, not at once: it may come back', () => {
    const items = [item('p1', 90)];
    const a = readAsks(undefined, [asked('q1', 0)], items, 1000, reached);
    const b = readAsks(a, [], items, 2000, reached);
    expect(b.of).toEqual({ p1: 'q1' });
    expect(overItems(b)).toEqual([]);
    expect(overItems(readAsks(b, [], items, 7999, reached))).toEqual([]);
    expect(overItems(readAsks(b, [], items, 8000, reached))).toEqual(['p1']);
  });
  it('any open question keeps every notice, also one put away or of another notice, and the seconds begin anew', () => {
    const items = [item('p1', 90)];
    const a = readAsks(readAsks(undefined, [asked('q1', 0)], items, 1000, reached), [], items, 2000, reached);
    const b = readAsks(a, [asked('q9', 60_000, { hidden: true })], items, 9000, reached);
    expect(overItems(b)).toEqual([]);
    const c = readAsks(b, [], items, 10_000, reached);
    expect(overItems(c)).toEqual([]);
    expect(overItems(readAsks(c, [], items, 16_000, reached))).toEqual(['p1']);
  });
  it('the notice of an open question stays, though it first seemed to be of the one before', () => {
    const early = [item('p1', 0)], both = [item('p1', 0), item('p2', 3000)];
    let r = readAsks(undefined, [asked('q1', 0)], early, T + 500, { p1: T });
    // Begun before q2 was asked, answered after the inbox had brought p2.
    r = readAsks(r, [], [both[1]], T + 2900, { p1: T, p2: T + 3100 });
    expect(r.goneSince).toEqual({});
    r = readAsks(r, [asked('q2', 3000)], [both[1]], T + 4000, { p1: T, p2: T + 3100 });
    expect(r.of).toEqual({ p2: 'q2' });
    r = readAsks(r, [asked('q2', 3000)], [both[1]], T + 9500, { p1: T, p2: T + 3100 });
    expect(overItems(r)).toEqual([]);
  });
  it('a notice is matched anew at each reading', () => {
    const only = [item('p2', 3000)];
    const a = readAsks(undefined, [asked('q1', 0)], only, 1000);
    expect(a.of).toEqual({ p2: 'q1' });
    expect(readAsks(a, [asked('q2', 3000)], only, 2000).of).toEqual({ p2: 'q2' });
  });
  it('a question keeps its notice after that has left the inbox, so that the next one is not taken for it', () => {
    const a = readAsks(undefined, [asked('q1', 0)], [item('p1', 50)], 1000);
    expect(readAsks(a, [], [item('p2', 3000)], 2000).of).toEqual({});
  });
  it('a reading begun before the notice reached the phone does not count', () => {
    const items = [item('p1', 90)];
    const a = readAsks(undefined, [asked('q1', 0)], [], 1000);
    const b = readAsks(a, [], items, 2000, { p1: 2500 });
    const c = readAsks(b, [], items, 8500, { p1: 2500 });
    expect(c.of).toEqual({ p1: 'q1' });
    expect(overItems(c)).toEqual([]);
    expect(overItems(readAsks(c, [], items, 14_500, { p1: 2500 }))).toEqual(['p1']);
  });
  it('one of a question that nobody listed is never put away: Claude may still wait', () => {
    const items = [item('p', 60_000)];
    const a = readAsks(undefined, [asked('q1', 0)], items, 1000, { p: 0 });
    expect(overItems(readAsks(readAsks(a, [], items, 2000, { p: 0 }), [], items, 60_000, { p: 0 }))).toEqual([]);
  });
  it('an answer that arrives late does not undo a newer one', () => {
    const a = readAsks(undefined, [], [], 5000);
    expect(readAsks(a, [asked('q1', 0)], [], 4000)).toBe(a);
  });
});
