import type { ActionItem, ChatItem } from './agentChatApi';
import type { InboxItem } from './api';
import { actionLine, cut, CUT_AT, inputText, noticesOf, resultText, rowsOf, stepsLine } from './chatItems';
import { EMPTY_VIEW } from './chatView';

const act_ = (id: string, over: Partial<ActionItem> = {}): ActionItem => ({ id, t: 'action', tool: 'Bash', input: { command: `run ${id}` }, result: 'out', failed: false, done: true, ...over });
const reply = (id: string, text = `text of ${id}`): ChatItem => ({ id, t: 'reply', text, done: true });
const view = (...items: ChatItem[]) => ({ ...EMPTY_VIEW, items });
const ids = (items: ChatItem[]) => rowsOf(view(...items)).map((r) => (r.kind === 'steps' ? r.actions.map((a) => a.id).join('+') : r.id));

describe('rowsOf', () => {
  it('keeps the order and folds finished actions in a row', () => {
    expect(ids([reply('r1'), act_('a'), act_('b'), reply('r2'), act_('c')])).toEqual(['r1', 'a+b', 'r2', 'c']);
  });
  it('one that still runs stands by itself, and ends the row', () => {
    const rows = rowsOf(view(act_('a'), act_('b', { done: false, result: null }), act_('c')));
    expect(rows.map((r) => r.kind)).toEqual(['steps', 'running', 'steps']);
  });
  it('a run keeps its id when earlier actions join it', () => {
    const now = rowsOf(view(act_('b'), act_('c')))[0].id;
    expect(rowsOf(view(act_('a'), act_('b'), act_('c')))[0].id).toBe(now);
  });
  it('skips a kind that is not known, which does not break a run', () => {
    const odd = { id: 'x', t: 'from_the_future' } as unknown as ChatItem;
    expect(ids([act_('a'), odd, act_('b')])).toEqual(['a+b']);
  });
  it('leaves out an open question, which stands at the field, and keeps one that is over', () => {
    const q = (id: string, state: string) => ({ id, t: 'question', question: { id, state } }) as unknown as ChatItem;
    expect(ids([q('q1', 'answered'), q('q2', 'open'), q('q3', 'gone')])).toEqual(['q1', 'q3']);
  });
});

it('the folded line says how many, and what failed or was refused', () => {
  expect(stepsLine([act_('a')])).toBe('1 step');
  expect(stepsLine([act_('a'), act_('b', { failed: true }), act_('c', { failed: true, denied: true }), act_('d'), act_('e')])).toBe('5 steps, 1 failed, 1 denied');
});

it('an action\u2019s line names the tool and what it was given, on one line', () => {
  expect(actionLine(act_('a', { input: { command: 'ls\n-l\u202e' } }))).toBe('Bash: ls\\n-l\\u{202E}');
  expect(actionLine(act_('a', { tool: 'Read', input: { file_path: '/a/b' } }))).toBe('Read: /a/b');
  expect(actionLine(act_('a', { tool: 'mcp__x', input: {} }))).toBe('mcp__x');
});

describe('input and result', () => {
  it('a command as it is, the rest named, and a change of files line by line', () => {
    expect(inputText(act_('a', { input: { command: 'a\nb', description: 'Both' } }))).toBe('a\nb\ndescription: Both');
    expect(inputText(act_('a', { tool: 'Edit', input: { old_string: 'x\ny', replace_all: true } }))).toBe('old_string:\nx\ny\nreplace_all: true');
    expect(inputText(act_('a', { tool: 'Patch', input: { changes: [{ path: 'a.py', kind: 'update', diff: '-old\n+new\n' }] } }))).toBe('Changed file: a.py\n-old\n+new');
  });
  it('what hides is spelled out, and Windows line ends are plain', () => {
    expect(resultText(act_('a', { result: 'one\r\ntwo\u200b' }))).toBe('one\ntwo\\u{200B}');
  });
  it('says why there is no result', () => {
    expect(resultText(act_('a', { done: false, result: null }))).toBe('Still running.');
    expect(resultText(act_('a', { denied: true, failed: true, result: null }))).toBe('Was not run.');
    expect(resultText(act_('a', { result: null }))).toBe('Did not finish.');
    expect(resultText(act_('a', { result: null }), [{ id: 'a' }])).toBe('Goes on in the background.');
    expect(resultText(act_('a', { result: '' }))).toBe('No output.');
  });
  it('are cut at 20,000 characters, never within one', () => {
    expect(CUT_AT).toBe(20_000);
    expect(cut('x'.repeat(CUT_AT))).toEqual({ text: 'x'.repeat(CUT_AT), cut: false });
    expect(cut('x'.repeat(CUT_AT + 1))).toEqual({ text: 'x'.repeat(CUT_AT), cut: true });
    expect(cut(`${'x'.repeat(CUT_AT - 1)}😀`).text).toBe('x'.repeat(CUT_AT - 1));
  });
});

it('a reply\u2019s notice is that of the newest reply with its first line', () => {
  const notice = (id: string, first_line: string, at: string, kind: InboxItem['kind'] = 'reply') => ({ id, kind, first_line, created_at: at }) as InboxItem;
  const items = [reply('r1', '# Done\nmore'), reply('r2', 'Other'), reply('r3', 'Done'), { id: 'r4', t: 'reply', text: 'Done', done: false } as ChatItem];
  expect([...noticesOf(items, [notice('n1', 'Done', '2027-01-01T00:00:00Z'), notice('n2', 'Done', '2027-01-01T00:01:00Z'), notice('n3', 'Gone', '2027-01-01T00:02:00Z'), notice('p', 'Done', '', 'permission')])])
    .toEqual([['r3', 'n2'], ['r1', 'n1']]);
});
