import type { ChatQuestion, ChatRow } from './agentChatApi';
import { agentOf, chatLine, chatTitle, forgetQuestions, forgetRows, isChatId, runningChats } from './agentChats';
import type { InboxItem } from './api';

const row = (over: Partial<ChatRow> = {}) => ({ id: 'c_1', agent_name: 'Codex', title: 'Fix the login', status: 'idle', ...over }) as ChatRow;
const notice = (session_id: string | null, message: string | null = null) => ({ session_id, message }) as InboxItem;

it('a chat is known by its id', () => {
  expect(isChatId('c_1a2b3c4d')).toBe(true);
  expect(isChatId('ba49ae64424c')).toBe(false);
  expect(isChatId(null)).toBe(false);
});

it('a chat is called by its title, a new one says so, and a locked one by its agent', () => {
  expect(chatTitle(row())).toBe('Fix the login');
  expect(chatTitle(row({ title: '' }))).toBe('New chat');
  expect(chatTitle(row({ title: null }))).toBe('Codex');
});

it.each([['asking', 'Asks you something'], ['working', 'Working'], ['starting', 'Starting'], ['ended', 'Ended'], ['idle', 'Waits for you']] as const)(
  'a chat that is %s: %s', (status, words) => expect(chatLine(row({ status }))).toBe(words));

it('the running ones are those that have not ended', () => {
  expect(runningChats([row(), row({ id: 'c_2', status: 'ended' })]).map((c) => c.id)).toEqual(['c_1']);
});

it('whose notice it is: a terminal is Claude\u2019s, a chat\u2019s by its row, else by what the notice says', () => {
  expect(agentOf([row()], notice('ba49ae64424c'))).toBe('Claude');
  expect(agentOf(null, notice(null))).toBe('Claude');
  expect(agentOf([row()], notice('c_1'))).toBe('Codex');
  for (const message of ['Codex asks you something', 'Codex has a plan for you', 'Codex wants to use Bash']) {
    expect(agentOf([], notice('c_9', message))).toBe('Codex');
  }
  expect(agentOf(null, notice('c_9'))).toBeNull();
});

it('a status that is not known is not taken for work', () => {
  expect(chatLine(row({ status: 'resting' as ChatRow['status'] }))).toBe('Running');
});

describe('what of the chats stays in memory', () => {
  const full = row({ title: 'secret', reason: 'why', models: [{ value: 'm', name: 'M' }], background: [{ id: 'b', text: 'npm run dev' }], handoffs: [{ id: 'h', text: 'sudo x' }] });
  const bare = { ...full, title: null, reason: null, models: [], background: [], handoffs: [] };
  const rows = { a: { rows: [full], token: 'U' }, b: { rows: [full], token: undefined } };
  const question = { id: 'q' } as ChatQuestion;
  const reads = { 'a c_1': { key: 'a', of: { p1: question, p2: question }, at: 1, token: 'U' } };
  const all = () => true;

  it('all of it while its unlock holds, and the very same objects', () => {
    expect(forgetRows(rows, () => 'U')).toBe(rows);
    expect(forgetQuestions(reads, () => 'U', all)).toBe(reads);
  });
  it.each([undefined, 'V'])('with the unlock gone or replaced (%s) the words are no longer there', (token) => {
    expect(forgetRows(rows, () => token)).toEqual({ a: { rows: [bare], token: undefined }, b: rows.b });
    expect(forgetQuestions(reads, () => token, all)).toEqual({});
  });
  it('a question without its notice goes, and a chat without any', () => {
    expect(forgetQuestions(reads, () => 'U', (_key, item) => item === 'p2')['a c_1'].of).toEqual({ p2: question });
    expect(forgetQuestions(reads, () => 'U', () => false)).toEqual({});
  });
});
