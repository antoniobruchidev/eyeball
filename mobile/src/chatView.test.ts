import type { ChatItem, ChatState } from './agentChatApi';
import { addEarlier, EMPTY_VIEW, oldest, reduce, type ChatViewState } from './chatView';

const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', agent_name: 'Claude', session_id: 's', title: 'T', branch: 'main', status: 'idle', mode: 'default', modes: [], model: null,
  models: [], commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
});
const reply = (id: string, text = id, done = true): ChatItem => ({ id, t: 'reply', text, done });
const user = (id: string): ChatItem => ({ id, t: 'user', text: id, from: 'owner' });
const note = (id: string, text = id): ChatItem => ({ id, t: 'note', text, offer: null });
const action = (id: string, done = true): ChatItem =>
  ({ id, t: 'action', tool: 'Bash', input: {}, result: done ? '' : null, failed: false, done });
const question = (id: string, open: boolean): ChatItem => ({
  id, t: 'question', question: {
    id, kind: 'permission', tool: 'Bash', title: 'Run?', input: {}, why: null, always: null, mode_after: null,
    state: open ? 'open' : 'answered', answer: null,
  },
});
const view = (items: ChatItem[], earlier = false): ChatViewState => ({ state: state(), items, earlier });
const snapshot = (items: ChatItem[], earlier = false) => ({ f: 'snapshot' as const, state: state(), items, earlier });
const ids = (v: ChatViewState) => v.items.map(item => item.id);

describe('reduce', () => {
  it('adds a new item at the end and replaces a known one where it stands', () => {
    const before = view([user('u'), action('a', false), reply('r')]);
    const after = reduce(before, { f: 'item', item: action('a') });
    expect(ids(after)).toEqual(['u', 'a', 'r']);
    expect(after.items[1]).toMatchObject({ done: true });
    expect(before.items[1]).toMatchObject({ done: false });
    expect(ids(reduce(after, { f: 'item', item: reply('r2') }))).toEqual(['u', 'a', 'r', 'r2']);
  });

  it('appends a piece to its reply and leaves the others as they are', () => {
    const before = view([reply('r', 'Hel', false), reply('s')]);
    const after = reduce(before, { f: 'piece', id: 'r', text: 'lo' });
    expect(after.items[0]).toMatchObject({ text: 'Hello', done: false });
    expect(after.items[1]).toBe(before.items[1]);
    expect(reduce(before, { f: 'piece', id: 'nowhere', text: 'x' })).toBe(before);
  });

  it('takes a new state', () => {
    expect(reduce(view([]), { f: 'state', state: state({ status: 'working' }) }).state?.status).toBe('working');
  });

  it('a snapshot replaces all', () => {
    const after = reduce(view([user('u'), reply('r', 'old')]), snapshot([reply('r', 'new'), reply('s')]));
    expect(after.items).toEqual([reply('r', 'new'), reply('s')]);
    expect(reduce(EMPTY_VIEW, snapshot([user('u')], true))).toMatchObject({ earlier: true, items: [user('u')] });
  });

  it('keeps the earlier pages in front of a snapshot that still joins them', () => {
    const before = view([user('u0'), reply('r0'), user('u1'), reply('r1'), reply('r2')], false);
    const after = reduce(before, snapshot([reply('r1', 'newer'), reply('r2'), reply('r3')], true));
    expect(ids(after)).toEqual(['u0', 'r0', 'u1', 'r1', 'r2', 'r3']);
    expect(after.items[3]).toMatchObject({ text: 'newer' });
    expect(after.earlier).toBe(false);
  });

  it('drops them when they no longer join: that would leave a hole', () => {
    const after = reduce(view([reply('r0'), reply('r1')], false), snapshot([reply('r8'), reply('r9')], true));
    expect(ids(after)).toEqual(['r8', 'r9']);
    expect(after.earlier).toBe(true);
  });

  it('shows an old question that the snapshot still has only once', () => {
    const before = view([reply('r0'), question('q', true), reply('r1')], true);
    const after = reduce(before, snapshot([question('q', true), reply('r1')], true));
    expect(ids(after)).toEqual(['r0', 'q', 'r1']);
  });

  it('drops earlier items whose end was missed while away', () => {
    const late = snapshot([reply('r1')], true);
    expect(ids(reduce(view([action('a', false), reply('r1')]), late))).toEqual(['r1']);
    expect(ids(reduce(view([question('q', true), reply('r1')]), late))).toEqual(['r1']);
  });
});

describe('earlier messages', () => {
  it('are asked for by the oldest reply or action', () => {
    expect(oldest(view([question('q', true), user('u'), action('a'), reply('r')]))).toBe('a');
    expect(oldest(view([user('u')]))).toBeNull();
  });

  it('are never asked for by one that the session\'s own file has not at that place', () => {
    const long = view([action('cmd', false), reply('r1'), reply('r2')], true);
    const after = reduce(long, { f: 'item', item: { ...action('cmd'), unplaced: true } as ChatItem });
    expect(oldest(after)).toBe('r1');
  });

  it('take the place of all before the one they were asked for by, but for what they can\'t have', () => {
    const stopped = { ...reply('cut'), unplaced: true } as ChatItem;
    const now = view([user('mine'), stopped, note('n'), question('old', false), question('q', true), user('mine2'), reply('r1')], true);
    const after = addEarlier(now, 'r1', { items: [reply('r0'), user('stored'), user('stored2')], earlier: true });
    expect(ids(after)).toEqual(['r0', 'stored', 'stored2', 'cut', 'n', 'q', 'r1']);
  });

  it('show a note that they have too only once, also if it has another id there', () => {
    const now = view([note('cleared_s'), note('n_1', 'summed up'), reply('r1')], true);
    const page = [note('cleared_s'), reply('r0'), note('stored', 'summed up')];
    expect(ids(addEarlier(now, 'r1', { items: page, earlier: false }))).toEqual(['cleared_s', 'r0', 'stored', 'r1']);
  });

  it('go on top, and none is there twice', () => {
    const after = addEarlier(view([reply('r1'), reply('r2')], true), 'r1',
      { items: [reply('r0'), reply('r2')], earlier: false });
    expect(ids(after)).toEqual(['r0', 'r1', 'r2']);
    expect(after.earlier).toBe(false);
  });

  it('that come too late, after a snapshot or a second time, are not added', () => {
    const now = view([reply('r5')], true);
    expect(addEarlier(now, 'r1', { items: [reply('r0')], earlier: false })).toBe(now);
  });
});
