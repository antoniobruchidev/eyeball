import type { ChatRow } from './agentChatApi';
import { offLine } from './computerText';
import type { ComputerView, RepoRow } from './computers';
import { agentLine, repoList, repoStatuses, stateLine, waits, type RepoStatus } from './repoStatus';
import type { Server } from './servers';
import type { ServerSummary } from './serverStatus';

const conn = { host: 'my-box.example.ts.net', port: 7307, token: 't', secure: true };
const row = (slug: string, over: Partial<RepoRow> = {}): RepoRow => ({
  slug, server_id: slug, name: slug, state: 'running', port: 7317, secure: true, remote: true, host: null, to_check: 0, failed: 0,
  hooks: 'ok', outdated: false, log: [], ...over,
});
const computer = (id: string, repos: RepoRow[], over: Partial<ComputerView> = {}): ComputerView => ({
  id, name: id, conn, repos, seenAt: 1, old: [], buzzes: [], status: 'ok', terminalLock: 'required', ...over,
});
const of = (c: string, slug: string, over: Partial<Server> = {}): Server => ({ id: slug, project: slug, conn, key: `${slug}@${c}`, computer: c, slug, state: 'running', ...over });
const single = (id: string): Server => ({ id, project: id, conn });
const up: ServerSummary = { status: 'ok', pending: 2, first: 'x', items: [], room: 1, seenAt: 9 };

describe('repoStatuses', () => {
  it('goes by the order of the Repos page: each computer as it lists them, then the single ones', () => {
    const servers = [single('alone'), of('m1', 'a'), of('m1', 'b'), of('m2', 'c')];
    const computers = [computer('m1', [row('b'), row('gone', { server_id: null }), row('a')]), computer('m2', [row('c')])];
    const all = repoStatuses({ servers, computers, summaries: { 'b@m1': up }, roles: { 'b@m1': 'owner' }, sessions: {}, chats: { 'b@m1': [] } });
    expect(all.map((r) => r.key)).toEqual(['b@m1', 'a@m1', 'c@m2', 'alone']);
    expect(all[0]).toMatchObject({ name: 'b', computer: 'm1', role: 'owner', off: false, status: 'ok', seenAt: 9, pending: 2, first: 'x', room: 1, sessions: null, chats: [] });
    expect(all[1]).toMatchObject({ role: undefined, status: undefined, seenAt: 0, pending: 0, items: [] });
    expect(all[3].computer).toBeNull();
  });
  it('two repos of one name say where they are', () => {
    const all = repoStatuses({
      servers: [single('shop'), of('m1', 'shop'), of('m2', 'shop'), of('m1', 'b')],
      computers: [computer('m1', [row('shop'), row('b')]), computer('m2', [row('shop')])], summaries: {}, roles: {}, sessions: {}, chats: {},
    });
    expect(all.map((r) => r.name)).toEqual(['shop on m1', 'b', 'shop on m2', `shop on ${conn.host}`]);
  });
});

describe('repoList', () => {
  const server = of('m1', 'a');
  it('has every repo of a computer, also one without an address, and the single ones last', () => {
    const c = computer('m1', [row('a'), row('new', { state: 'not_set_up', server_id: null }), row('lost', { state: 'missing', server_id: null }),
      row('home', { remote: false }), row('first', { state: 'stopped', server_id: null })]);
    const { groups, singles } = repoList([server, single('alone')], [c]);
    expect(groups[0].rows.map((r) => [r.name, r.key, r.reason])).toEqual([
      ['a', 'a@m1', null],
      ['new', null, 'Not set up yet. Do that in the repo manager on the computer'],
      ['lost', null, 'Its folder is missing'],
      ['home', null, 'Listens only on the computer'],
      ['first', null, 'Never started yet. Start it in the repo manager on the computer'],
    ]);
    expect(singles).toEqual(['alone']);
  });
  it.each(['rejected', 'waiting', 'denied'] as const)('a computer that is %s has a sentence in place of its repos', (status) => {
    const { groups } = repoList([server], [computer('m1', [row('a')], { status })]);
    expect(groups[0].rows).toEqual([]);
    expect(groups[0].instead).toEqual(expect.stringMatching(/^Scan its code again|let this phone in|not allowed/));
  });
  it('one that does not answer keeps its repos', () => {
    const { groups } = repoList([server], [computer('m1', [row('a')], { status: 'offline' })]);
    expect([groups[0].rows.length, groups[0].instead]).toEqual([1, null]);
  });
  it('a computer without repos says how one gets there', () => {
    expect(repoList([], [computer('m1', [])]).groups[0].instead).toMatch(/Add one in the repo manager/);
  });
});

describe('the state of a repo in words', () => {
  const r = (over: Partial<RepoStatus> = {}): RepoStatus => ({
    key: 'a', name: 'a', computer: 'm1', computerId: 'm1', role: 'owner', off: false, status: 'ok', seenAt: 0, pending: 0, first: null, items: [], room: 0, sessions: [], chats: [], ...over,
  });
  const item = (kind: 'reply' | 'permission') => ({ id: kind, kind, session_id: null, created_at: '', first_line: '', message: null, path: null, checkout: null, reason: null, is_dir: false });
  const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
  it('what Claude does and what waits', () => {
    expect(stateLine(r(), 0)).toBe('Running');
    expect(stateLine(r({ sessions: [claude], pending: 3 }), 0)).toBe('Claude is running, 3 to check');
    expect(stateLine(r({ items: [item('permission'), item('reply')], room: 1 }), 0)).toBe('Claude asks you something, 1 new message');
    expect(stateLine(r({ items: [item('reply')], sessions: [claude] }), 0)).toBe('Claude has replied');
  });
  it('why there is nothing to say', () => {
    expect(stateLine(r({ status: undefined }), 0)).toBe('Connecting…');
    expect(stateLine(r({ status: 'offline', seenAt: 1, pending: 3 }), 60_001)).toBe('Does not answer, last seen 1 minute ago');
    expect(stateLine(r({ status: 'offline' }), 0)).toBe('Does not answer');
    expect(stateLine(r({ status: 'rejected' }), 0)).toBe('Its token has changed: connect it again');
    expect(stateLine(r({ status: 'waiting' }), 0)).toBe('Waiting for approval');
    expect(stateLine(r({ status: 'denied' }), 0)).toBe('This phone is not allowed');
  });
  it('the number is what waits; a repo that is off has none', () => {
    expect(waits(r({ pending: 3, items: [item('permission'), item('reply')], room: 2 }))).toBe(7);
    expect(waits(r({ pending: 3, off: true }))).toBe(0);
  });
  it('one that does not run says why', () => {
    expect(offLine('stopped', 'ok')).toBe('Stopped');
    expect(offLine('failed', 'ok')).toBe('Could not start');
    expect(offLine('starting', 'offline')).toBe('Starting…');
    expect(offLine('running', undefined)).toBe('Connecting…');
    expect(offLine('running', 'rejected')).toMatch(/Scan/);
  });
});

describe('the chats in that line', () => {
  const r = (over: Partial<RepoStatus> = {}): RepoStatus => ({
    key: 'a', name: 'a', computer: 'm1', computerId: 'm1', role: 'owner', off: false, status: 'ok', seenAt: 0, pending: 0, first: null, items: [], room: 0, sessions: [], chats: [], ...over,
  });
  const codex = (status: string, id = 'c_1') => ({ id, agent_name: 'Codex', status }) as ChatRow;
  const claude = { id: 's', agent: 'claude', exited: false, foreground_agent: 'claude', at_prompt: false, label: null, handoff: null };
  const item = (kind: 'reply' | 'permission', session_id: string) => ({ id: kind + session_id, kind, session_id, created_at: '', first_line: '', message: null, path: null, checkout: null, reason: null, is_dir: false });
  it('a chat with no terminal', () => {
    expect(stateLine(r({ chats: [codex('working')], sessions: [] }), 0)).toBe('Codex is working');
    expect(stateLine(r({ chats: [codex('starting')] }), 0)).toBe('Codex is starting');
    expect(stateLine(r({ chats: [codex('idle')], sessions: null }), 0)).toBe('Codex chat open');
    expect(stateLine(r({ chats: [codex('asking')] }), 0)).toBe('Codex asks you something');
    expect(stateLine(r({ chats: [codex('ended')] }), 0)).toBe('Running');
    expect(stateLine(r({ chats: null }), 0)).toBe('Running');
  });
  it('a status that is not known is not taken for work', () => {
    expect(stateLine(r({ chats: [codex('resting')] }), 0)).toBe('Codex chat open');
  });
  it('names both when Claude and Codex run, the most urgent first, and each once', () => {
    expect(agentLine(r({ sessions: [claude], chats: [codex('working')] }))).toBe('Codex is working, Claude is running');
    expect(agentLine(r({ sessions: [claude], chats: [codex('idle'), codex('working', 'c_2')] }))).toBe('Codex is working, Claude is running');
  });
  it('the notices of a chat name its agent, also when the chat has gone', () => {
    expect(agentLine(r({ items: [item('permission', 'c_1')], sessions: [claude], chats: [codex('asking')] }))).toBe('Codex asks you something, Claude is running');
    expect(agentLine(r({ items: [item('reply', 'c_1')], chats: [codex('idle')] }))).toBe('Codex has replied');
    expect(agentLine(r({ items: [item('reply', 'c_9')] }))).toBe('A chat has replied');
  });
});
