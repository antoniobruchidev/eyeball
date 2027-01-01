import type { ChatRow } from './agentChatApi';
import { agentOf, chatLine, chatTitle, isChatId, runningChats } from './agentChats';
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
