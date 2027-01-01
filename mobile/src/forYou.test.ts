import type { ChatQuestion, ChatRow } from './agentChatApi';
import type { AgentSession, Device, InboxItem, Question } from './api';
import { readAsks } from './ask';
import { badge, deviceNotices, forYou, lineLabel, quiet, troubles } from './forYou';
import type { RepoStatus } from './repoStatus';

const NOW = Date.parse('2026-12-23T12:00:00Z');
const item = (id: string, kind: InboxItem['kind'], minutesAgo: number, over: Partial<InboxItem> = {}): InboxItem => ({
  id, kind, session_id: 'sess', created_at: new Date(NOW - minutesAgo * 60_000).toISOString(), first_line: `line of ${id}`, message: null,
  path: null, checkout: null, reason: null, is_dir: false, ...over,
});
const session = (over: Partial<AgentSession> = {}): AgentSession => ({
  id: 'sess', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null, ...over,
});
const repo = (key: string, over: Partial<RepoStatus> = {}): RepoStatus => ({
  key, name: key, computer: 'my-box', computerId: 'm1', role: 'owner', off: false, status: 'ok', seenAt: NOW, pending: 0, first: null, items: [], room: 0,
  sessions: [], chats: [], ...over,
});
const ids = (lines: { key: string }[]) => lines.map((l) => l.key);

describe('forYou', () => {
  it('nothing waits: every part is empty', () => {
    expect(forYou([repo('a')])).toEqual({ asks: [], checks: [], fresh: [], working: [] });
    expect(badge(forYou([repo('a')]))).toBe(0);
  });
  it('asks: a card per question from all repos, the oldest first, leading to its terminal', () => {
    const { asks } = forYou([
      repo('a', { items: [item('new', 'permission', 1), item('old', 'permission', 9, { message: 'Run the tests?', session_id: 's 1' })] }),
      repo('b', { items: [item('mid', 'permission', 5)] }),
    ]);
    expect(asks.map((l) => l.id)).toEqual(['ask a old', 'ask b mid', 'ask a new']);
    expect(asks[0]).toMatchObject({ title: 'Claude in a asks', detail: 'Run the tests?', route: '/repo/a/terminal?session=s%201' });
    expect(asks[1].detail).toBe('line of mid');
    expect(asks.map((l) => l.item)).toEqual(['old', 'mid', 'new']);
  });
  const q = (id: string, minutesAgo: number, over: Partial<Question> = {}): Question => ({
    id, tool: 'Bash', input: null, cut: false, answerable: true, hidden: false, at: new Date(NOW - minutesAgo * 60_000).toISOString(), ...over,
  });
  it('asks: the questions themselves where they were read, each once, in place of their notices', () => {
    const items = [item('p1', 'permission', 9)];
    const { asks } = forYou([repo('a', { items })], { 'a sess': readAsks(undefined, [q('q1', 9), q('q2', 1)], items, 5) });
    expect(asks.map((l) => [l.id, l.question?.id, l.session, l.readAt])).toEqual([['ask a q1', 'q1', 'sess', 5], ['ask a q2', 'q2', 'sess', 5]]);
  });
  it('asks: one that was put away, or is answered, has no line; a notice of no known question keeps its own', () => {
    const items = [item('p1', 'permission', 9), item('late', 'permission', 3)];
    const hidden = readAsks(undefined, [q('q1', 9, { hidden: true })], items, 5);
    expect(forYou([repo('a', { items })], { 'a sess': hidden }).asks.map((l) => [l.id, l.question])).toEqual([['ask a late', null]]);
    expect(forYou([repo('a', { items })], { 'a sess': readAsks(hidden, [], items, 6) }).asks.map((l) => l.id)).toEqual(['ask a late']);
    expect(badge(forYou([repo('a', { items })], { 'a sess': hidden }))).toBe(1);
  });
  it('to check: one line per repo in the order given, however many checks it has', () => {
    const { checks } = forYou([repo('b', { pending: 1199, first: 'Pay button' }), repo('a', { pending: 1, first: 'Search' }), repo('c')]);
    expect(checks).toHaveLength(2);
    expect(checks[0]).toMatchObject({ title: 'b', detail: '1199 checks, first: Pay button', count: 1199, route: '/repo/b/checks' });
    expect(checks[1]).toMatchObject({ title: 'a', detail: 'Search', count: 1 });
  });
  it('new: replies, then files, then the room, one line each per repo', () => {
    const { fresh } = forYou([
      repo('a', { items: [item('r1', 'reply', 9), item('r2', 'reply', 2), item('f1', 'file', 3, { path: 'docs/plan.md' })], room: 2 }),
      repo('b', { room: 1 }),
    ]);
    expect(fresh.map((l) => [l.title, l.detail, l.route])).toEqual([
      ['a: 2 replies from Claude', 'line of r2', '/repo/a/claude/sess?item=r2'],
      ['a: Claude sent a file', 'docs/plan.md', '/repo/a/file?item=f1'],
      ['a: 2 new messages', 'In the room', '/repo/a/room'],
      ['b: 1 new message', 'In the room', '/repo/b/room'],
    ]);
  });
  it('one reply is named for what it is; several files lead to the page that lists them; a folder to the tree', () => {
    const lines = (items: InboxItem[]) => forYou([repo('a', { items })]).fresh.map((l) => [l.title, l.route]);
    expect(lines([item('r', 'reply', 1)])).toEqual([['a: Claude has replied', '/repo/a/claude/sess?item=r']]);
    expect(lines([item('f', 'file', 1, { path: 'x' }), item('g', 'file', 2, { path: 'y' })])).toEqual([['a: Claude sent 2 files', '/repo/a/claude?all=1']]);
    expect(lines([item('f', 'file', 1, { path: 'docs', is_dir: true })])).toEqual([['a: Claude sent a folder', '/repo/a/files?prefix=docs']]);
  });
  it('going on: where Claude runs and nothing of it waits', () => {
    const { working } = forYou([
      repo('a', { sessions: [session()] }),
      repo('asks', { sessions: [session()], items: [item('p', 'permission', 1)] }),
      repo('done', { sessions: [session()], items: [item('r', 'reply', 1)] }),
      repo('ended', { sessions: [session({ exited: true })] }),
      repo('shell', { sessions: [session({ agent: null })] }),
      repo('unknown', { sessions: null }),
    ]);
    expect(working).toHaveLength(1);
    expect(working[0]).toMatchObject({ key: 'a', title: 'a: Claude is running', route: '/repo/a/claude' });
  });
  it('a repo that does not answer keeps its last lines, marked', () => {
    const f = forYou([repo('a', { status: 'offline', seenAt: NOW - 5 * 60_000, pending: 2, first: 'x', items: [item('p', 'permission', 9)] }), repo('b', { pending: 1, first: 'y' })]);
    expect(ids(f.checks)).toEqual(['a', 'b']);
    expect([f.asks[0].lastSeen, f.checks[0].lastSeen, f.checks[1].lastSeen]).toEqual([NOW - 5 * 60_000, NOW - 5 * 60_000, null]);
    expect(lineLabel(f.checks[0], NOW)).toBe('a, 2 checks, first: x, last seen 5 minutes ago');
    expect(lineLabel(f.checks[1], NOW)).toBe('b, y');
  });
  it('a repo that was stopped, or that turned this phone away, has none', () => {
    const full = { pending: 2, first: 'x', items: [item('p', 'permission', 9)], room: 3, sessions: [session()] };
    const f = forYou([repo('a', { ...full, off: true }), ...(['rejected', 'waiting', 'denied'] as const).map((status) => repo(status, { ...full, status }))]);
    expect(Object.values(f).flat()).toEqual([]);
  });
  it('a tester has the checks and the room, whatever else is there', () => {
    const f = forYou([repo('a', { role: 'tester', pending: 1, first: 'x', room: 1, items: [item('p', 'permission', 9), item('r', 'reply', 1)], sessions: [session()] })]);
    expect([f.asks.length, f.checks.length, f.fresh.map((l) => l.route), f.working.length]).toEqual([0, 1, ['/repo/a/room'], 0]);
  });
  it('the badge counts the lines of the first two parts', () => {
    const f = forYou([repo('a', { pending: 1199, first: 'x', items: [item('p', 'permission', 9), item('q', 'permission', 8), item('r', 'reply', 1)], room: 4 }), repo('b', { pending: 1, first: 'y' })]);
    expect(badge(f)).toBe(4);
  });
  it('every line has an id of its own that stays while the line changes', () => {
    const at = (pending: number, room: number) => Object.values(forYou([repo('a', { pending, first: `${pending}`, room, items: [item('r', 'reply', 1), item('f', 'file', 1, { path: 'x' })] })])).flat().map((l) => l.id);
    expect(new Set(at(1, 1)).size).toBe(4);
    expect(at(7, 9)).toEqual(at(1, 1));
  });
});

describe('chats in For you', () => {
  const codex = (over: Partial<ChatRow> = {}) => ({ id: 'c_1', agent_name: 'Codex', status: 'idle', title: 'x', ...over }) as ChatRow;
  const of = (id: string, kind: InboxItem['kind'], minutesAgo: number, over: Partial<InboxItem> = {}) => item(id, kind, minutesAgo, { session_id: 'c_1', ...over });
  it('a question and a reply name the agent and lead to the chat\u2019s page', () => {
    const f = forYou([repo('my-app', { chats: [codex()], items: [of('p', 'permission', 2, { message: 'Codex wants to use Bash' }), of('r', 'reply', 1)] })]);
    expect(f.asks).toMatchObject([{ title: 'Codex in my-app asks', who: 'Codex in my-app', detail: 'Codex wants to use Bash', session: 'c_1', item: 'p', route: '/repo/my-app/chat/c_1', question: null, chat: null }]);
    expect(f.fresh.map((l) => [l.title, l.route])).toEqual([['my-app: Codex has replied', '/repo/my-app/chat/c_1?item=r']]);
  });
  it('two notices, one question read: one card and one plain line', () => {
    const question = { id: 'q1' } as ChatQuestion;
    const items = [of('p1', 'permission', 9), of('p2', 'permission', 3)];
    const { asks } = forYou([repo('a', { chats: [codex()], items })], {}, { 'a c_1': { of: { p2: question }, at: 5 } });
    expect(asks.map((l) => [l.item, l.chat, l.question, l.readAt])).toEqual([['p1', null, null, 0], ['p2', question, null, 5]]);
  });
  it('a chat that is not in the list any more still has its lines', () => {
    const f = forYou([repo('a', { items: [of('p', 'permission', 2), of('r', 'reply', 1)] })]);
    expect(f.asks.map((l) => l.title)).toEqual(['A chat in a asks']);
    expect(f.fresh.map((l) => [l.title, l.route])).toEqual([['a: A chat has replied', '/repo/a/chat/c_1?item=r']]);
    const two = [of('r', 'reply', 1), of('s', 'reply', 2)];
    expect(forYou([repo('a', { chats: null, items: two })]).fresh[0].title).toBe('a: 2 replies');
  });
  it('replies of both are counted together', () => {
    const items = [of('r', 'reply', 1), item('s', 'reply', 2)];
    expect(forYou([repo('a', { chats: [codex()], items })]).fresh[0].title).toBe('a: 2 replies from Codex and Claude');
  });
  it('going on: running chats, unless something of the repo waits', () => {
    const { working } = forYou([
      repo('a', { chats: [codex({ status: 'working' })] }),
      repo('both', { chats: [codex()], sessions: [session()] }),
      repo('done', { chats: [codex()], items: [of('r', 'reply', 1)] }),
      repo('ended', { chats: [codex({ status: 'ended' })] }),
      repo('tester', { role: 'tester', chats: [codex()] }),
    ]);
    expect(working.map((l) => [l.title, l.route])).toEqual([
      ['a: Codex is working', '/repo/a/claude'], ['both: Claude is running, Codex chat open', '/repo/both/claude'],
    ]);
  });
});

describe('what is said when there is little to say', () => {
  const box = { id: 'm1', name: 'my-box', status: 'ok' as const, seenAt: NOW };
  it('a computer that does not answer, or needs the person', () => {
    expect(troubles([box], [repo('a')], NOW)).toEqual([]);
    expect(troubles([{ ...box, status: 'offline', seenAt: NOW - 60_000 * 60 }], [], NOW)).toEqual([
      { id: 'm1', text: 'my-box does not answer, last seen 1 hour ago', route: '/computer/m1' },
    ]);
    expect(troubles([{ ...box, status: 'rejected' }], [], NOW)[0].text).toBe('my-box needs its code scanned again');
    expect(troubles([{ ...box, status: 'waiting' }], [], NOW)[0].text).toBe('my-box has not let this phone in yet');
    expect(troubles([{ ...box, status: 'denied' }], [], NOW)[0].text).toBe('my-box does not allow this phone');
  });
  it('a repo of its own that does not answer; one of a computer only while the computer does', () => {
    const silent = { status: 'offline' as const, seenAt: 0 };
    expect(troubles([box], [repo('a', { ...silent, computer: null, computerId: null }), repo('b', silent)], NOW).map((t) => [t.text, t.route])).toEqual([
      ['a does not answer', '/repo/a'], ['b does not answer', '/repo/b'],
    ]);
    expect(troubles([{ ...box, status: 'offline' }], [repo('b', silent)], NOW)).toHaveLength(1);
    expect(troubles([], [repo('c', { computer: null, computerId: null, status: 'rejected' })], NOW)[0].text).toBe('c no longer takes this phone’s token');
  });
  it('two computers of one name: only the silent one speaks for its repos', () => {
    const r = repo('b', { status: 'offline', seenAt: 0, computerId: 'm2' });
    expect(troubles([{ ...box, status: 'offline', seenAt: 0 }, { ...box, id: 'm2' }], [r], NOW).map((t) => t.id)).toEqual(['m1', 'b']);
  });
  it('says that nothing waits only when somebody said so', () => {
    expect(quiet([repo('a')], [])).toBe('Nothing waits for you.');
    expect(quiet([repo('a', { status: undefined })], [])).toBe('Connecting…');
    expect(quiet([repo('a', { status: 'offline' })], [])).toBe('Nothing else waits for you.');
    expect(quiet([repo('a', { off: true })], [{ status: 'ok' }])).toBe('Nothing waits for you.');
    expect(quiet([repo('a', { off: true, status: undefined })], [{ status: undefined }])).toBe('Connecting…');
    expect(quiet([], [{ status: 'waiting' }])).toBe('Nothing else waits for you.');
  });
});

describe('deviceNotices', () => {
  const conn = { host: 'h', port: 1, token: 't', secure: true };
  const device = (id: string, kind: Device['kind']) => ({ id, name: `Pixel ${id}`, kind, state: 'pending', created_at: '' }) as Device;
  it('an owner device once, for its computer; a tester for the repo that knows it', () => {
    const of = (slug: string) => ({ id: slug, project: slug, conn, key: slug, computer: 'm1', slug, state: 'running' as const });
    const both = [device('1', 'owner'), device('2', 'tester')];
    expect(deviceNotices([of('a'), of('b'), { id: 'c', project: 'c', conn }], { a: both, b: [device('1', 'owner')], c: [device('9', 'owner')] })).toEqual([
      { id: 'm1 1', text: 'Pixel 1 asks to be let in', route: '/computer/m1' },
      { id: 'a 2', text: 'a: Pixel 2 asks to be let in', route: '/repo/a/device' },
      { id: 'c 9', text: 'c: Pixel 9 asks to be let in', route: '/repo/c/device' },
    ]);
  });
});
