import type { ChatQuestion } from './agentChatApi';
import { chatAskOf, chatCardOf, chatDrawing, modeName, outcomeOf } from './chatAsk';
import { MAX_PIECES, rulesOf, textOf } from './drawing';

const q = (over: Partial<ChatQuestion> = {}): ChatQuestion => ({
  id: 'q1', kind: 'permission', tool: 'Bash', title: 'Claude wants to run a command', input: { command: 'npm test' }, why: null, always: null,
  mode_after: null, state: 'open', answer: null, ...over,
});
const choices = (questions: unknown, over: Partial<ChatQuestion> = {}) => q({ kind: 'choice', tool: 'question', input: { questions }, ...over });

describe('chatAskOf: the kind says what it is, whatever the tool is called', () => {
  it('a choice and a plan', () => {
    expect(chatAskOf(choices([{ question: 'Q', options: [{ label: 'A' }] }], { tool: 'mcp__x__ask' }))).toMatchObject({ kind: 'options', allow: true });
    expect(chatAskOf(q({ kind: 'plan', tool: 'plan', input: { plan: '# Do it' } }))).toMatchObject({ kind: 'plan', plan: '# Do it', allow: true });
  });
  it('a permission is never taken for either, by the name of its tool or the look of its input', () => {
    for (const tool of ['AskUserQuestion', 'ExitPlanMode']) {
      expect(chatAskOf(q({ tool, input: { plan: 'p', questions: [{ question: 'Q', options: [] }] } }))).toMatchObject({ kind: 'fields', allow: false });
    }
    expect(chatAskOf(q())).toMatchObject({ kind: 'command', allow: true });
    expect(chatAskOf(q({ tool: 'Patch', input: { changes: [{ path: 'a', kind: 'add', diff: 'x' }] } }))).toMatchObject({ kind: 'fields', allow: true });
  });
  it('a question of Codex with no options takes own words', () => {
    expect(chatAskOf(choices([{ question: 'Name it?', multiSelect: false }]))).toMatchObject({ kind: 'options', allow: true, questions: [{ options: [] }] });
  });
  it.each([
    ['no questions', {}], ['an empty list', { questions: [] }], ['options that are no list', { questions: [{ question: 'Q', options: 'A' }] }],
    ['an option without a label', { questions: [{ question: 'Q', options: [{}] }] }], ['no text', { questions: [{ options: [] }] }],
    ['two options that read the same', { questions: [{ question: 'Q', options: [{ label: 'A' }, { label: 'A' }] }] }],
  ])('a choice with %s can only be denied', (_what, input) => {
    expect(chatAskOf(q({ kind: 'choice', input }))).toMatchObject({ kind: 'fields', allow: false });
  });
  it.each<[string, Partial<ChatQuestion>]>([
    ['a plan with no plan', { kind: 'plan', input: { plan: ' ' } }],
    ['a kind that is not known', { kind: 'spend' as ChatQuestion['kind'] }],
    ['an input that is no object', { input: 'rm' as unknown as ChatQuestion['input'] }],
    ['an input that is a list', { input: ['rm'] as unknown as ChatQuestion['input'] }],
    ['a folder that is no text', { folder: { a: 1 } as unknown as string }],
    ['a why that is no text', { why: 5 as unknown as string }],
  ])('%s can only be denied', (_what, over) => {
    expect(chatAskOf(q(over))).toMatchObject({ allow: false });
  });
});

describe('chatCardOf: every rule of cardOf, for a chat', () => {
  const card = (one: ChatQuestion, o: Partial<Parameters<typeof chatCardOf>[1]> = {}) =>
    chatCardOf(one, { unlocked: true, given: undefined, readAt: 1000, agentName: 'Codex', drawing: chatDrawing(one, 'Codex'), ...o });
  it('open: both answers', () => {
    expect(card(q())).toMatchObject({ kind: 'open', allow: true, deny: true, busy: false, note: null });
  });
  it('locked: nothing of it', () => {
    expect(card(q(), { unlocked: false })).toEqual({ kind: 'locked', note: null });
  });
  it('one that is answered or no longer asked, or in a state not known here, has no card', () => {
    for (const state of ['answered', 'gone', 'later'] as ChatQuestion['state'][]) expect(card(q({ state }))).toEqual({ kind: 'gone' });
  });
  it('what cannot be shown: only Deny, and the computer', () => {
    expect(card(q({ kind: 'choice', input: {} }))).toMatchObject({ allow: false, deny: true, note: 'This can not be shown here. Answer it on the computer.' });
    expect(card(q({ input: { command: 'a\u200b'.repeat(MAX_PIECES) } }))).toMatchObject({
      allow: false, deny: true, note: 'Too much to show here, so a part is left out. Deny it, or allow it on the computer.',
    });
    // The folder and the reason count too: what is left out of them is left out of the card.
    expect(card(q({ why: 'a\u200b'.repeat(MAX_PIECES) }))).toMatchObject({ allow: false, deny: true });
  });
  it('sending, answered, refused, not known', () => {
    expect(card(q(), { given: { kind: 'sending' } })).toMatchObject({ allow: false, deny: false, busy: true });
    expect(card(q(), { given: { kind: 'answered', at: 2000 } })).toEqual({ kind: 'gone' });
    expect(card(q(), { given: { kind: 'refused', at: 2000, reason: 'already_answered', text: 'Already answered.' } })).toEqual({ kind: 'gone' });
    const unknown = { kind: 'unknown', at: 2000 } as const;
    expect(card(q(), { given: unknown })).toMatchObject({ allow: false, deny: false, note: 'It is not known whether your answer arrived. Asking the computer…' });
    expect(card(q(), { given: unknown, readAt: 2001 })).toMatchObject({ allow: true, deny: true, note: 'Your answer may not have arrived: Codex still asks.' });
  });
});

it('chatDrawing: the folder, the reason, and what the agent says about a command by its name', () => {
  const d = chatDrawing(q({ input: { command: 'ls', description: 'Lists' }, folder: '/w/a\nb\u202e', why: 'Outside\u200b' }), 'Codex');
  expect(d.folder!.map((p) => p.text).join('')).toBe('/w/a\\nb\\u{202E}');
  expect(textOf(d.why!)).toContain('\\u{200B}');
  expect(d.blocks.map((b) => b.label)).toEqual([null, 'Codex says about it']);
  expect(chatDrawing(q(), 'Codex')).toMatchObject({ folder: null, why: null });
});

describe('rulesOf: what "always" would set, as it is shown', () => {
  it('each rule with what hides in it spelled out, and where it is saved', () => {
    const r = rulesOf({ rules: ['Bash(npm\u200b)', 'Read'], saved: 'for this chat only' })!;
    expect(r.rules.map((p) => p.map((x) => x.text).join(''))).toEqual(['Bash(npm\\u{200B})', 'Read']);
    expect(textOf(r.saved)).toBe('for this chat only');
    expect(r.whole).toBe(true);
  });
  it('more than a card draws is not whole', () => {
    expect(rulesOf({ rules: ['a\u200b'.repeat(MAX_PIECES)], saved: 's' })!.whole).toBe(false);
  });
  it.each([null, undefined, {}, { rules: [], saved: 's' }, { rules: 'Bash', saved: 's' }, { rules: [5], saved: 's' }, { rules: [' '], saved: 's' }, { rules: ['Bash'] }])(
    'nothing for %j', (always) => { expect(rulesOf(always as ChatQuestion['always'])).toBeNull(); });
});

it('modeName: the names of the server, else the mode as it is', () => {
  expect([modeName('default'), modeName('acceptEdits'), modeName('auto'), modeName('workspace'), modeName('read-only'), modeName('new\u200b')])
    .toEqual(['Asks first', 'Accepts edits', 'Automatic', 'Works in this repo', 'Reads only', 'new\\u{200B}']);
  expect(modeName('toString')).toBe('toString');
});

it('outcomeOf: what became of it, in short', () => {
  const done = (answer: string, over: Partial<ChatQuestion> = {}, reason: string | null = null, answers: Record<string, string> | null = null) =>
    outcomeOf(q({ state: 'answered', answer: { answer: answer as 'allow', reason, answers }, ...over }));
  expect([done('allow'), done('always'), done('deny'), done('deny', {}, 'No, not now')]).toEqual(['Allowed once', 'Always allowed', 'Denied', 'Denied: No, not now']);
  expect([done('allow', { kind: 'plan' }), done('deny', { kind: 'plan' })]).toEqual(['Approved', 'Kept planning']);
  expect(done('allow', { kind: 'choice' }, null, { A: 'Blue', B: 'Now' })).toBe('Blue; Now');
  expect([outcomeOf(q({ state: 'gone' })), done('maybe')]).toEqual(['No longer asked', 'No longer asked']);
});

it.each<[string, Partial<ChatQuestion>, string]>([
  ['rights until the turn ends', { tool: 'Permissions', input: { network: true } }, 'Allowed until this turn ends'],
  ['more until the session ends', { tool: 'Patch', input: { changes: [], 'also asks for, until this session ends': '/w' } }, 'Allowed until this session ends'],
  ['this once', { tool: 'Bash' }, 'Allowed once'],
])('outcomeOf says how long a yes lasts: %s', (_name, over, said) => {
  expect(outcomeOf(q({ ...over, state: 'answered', answer: { answer: 'allow', reason: null, answers: null } }))).toBe(said);
});

describe('chatDrawing: a change of files that Codex asks for', () => {
  // As `_changes` of the server's `codex_items.py` makes them.
  const changes = [
    { path: 'a.py', kind: 'update', diff: '@@ -1,2 +1,2 @@\n keep\n-old\n+new\u202e\n' },
    { path: 'new\nfile', kind: 'add', diff: '-one\ntwo\n' },
    { path: 'gone.txt', kind: 'delete', diff: 'bye' },
    { path: 'b.py', kind: 'update', moved_to: 'c.py', diff: '' },
    { path: 'empty', kind: 'add', diff: '' },
  ];
  const draw = (input: Record<string, unknown>) => chatDrawing(q({ tool: 'Patch', title: 'Codex wants to change files', input }), 'Codex');
  const lines = (d: ReturnType<typeof draw>) => d.blocks.map((b) => [b.label, textOf(b.text)]);
  it('each file with what is done to it and its lines, as they are', () => {
    const d = draw({ changes });
    expect(lines(d)).toEqual([
      ['Changed file', 'a.py'], [null, '@@ -1,2 +1,2 @@\n keep\n-old\n+new\\u{202E}'],
      ['New file', 'new\\nfile'], [null, '+ -one\n+ two'],
      ['Deleted file', 'gone.txt'], [null, '- bye'],
      ['Changed file', 'b.py'], ['Moved to', 'c.py'], ['No line is changed.', ''],
      ['New file', 'empty'], ['An empty file.', ''],
    ]);
    expect(d.blocks[1].text.some((p) => p.mark)).toBe(true);
    expect(d.whole).toBe(true);
  });
  it('what else it asks for stands under the files', () => {
    const d = draw({ changes: [changes[2]], 'also asks for, until this session ends': { 'may write in': ['/w'] } });
    expect(d.blocks.map((b) => textOf(b.name ?? []))).toEqual(['', '', 'also asks for, until this session ends']);
  });
  it.each<[string, unknown]>([
    ['no list', 'a.py'], ['an empty list', []], ['a kind that is not known', [{ path: 'a', kind: 'chmod', diff: '' }]],
    ['a key more', [{ path: 'a', kind: 'add', diff: 'x', mode: '777' }]], ['no diff', [{ path: 'a', kind: 'add' }]],
    ['a place that is no text', [{ path: 'a', kind: 'update', diff: '', moved_to: 5 }]], ['one that is none', [changes[0], null]],
  ])('%s: every field by its name, as before', (_what, odd) => {
    expect(draw({ changes: odd }).blocks.map((b) => textOf(b.name ?? []))).toEqual(['changes']);
  });
  it('more than a card draws: no yes, and it says so', () => {
    const one = q({ tool: 'Patch', input: { changes: [{ path: 'a', kind: 'add', diff: 'a\r\n'.repeat(MAX_PIECES) }] } });
    const drawing = chatDrawing(one, 'Codex');
    expect(drawing.whole).toBe(false);
    expect(chatCardOf(one, { unlocked: true, given: undefined, readAt: 1, agentName: 'Codex', drawing })).toMatchObject({ allow: false, deny: true });
    expect(textOf(drawing.blocks[1].text)).toContain('The rest is not shown');
  });
  it('only a Patch is read so', () => {
    expect(chatDrawing(q({ tool: 'mcp__x__y', input: { changes } }), 'Codex').blocks.map((b) => textOf(b.name ?? []))).toContain('changes');
  });
});
