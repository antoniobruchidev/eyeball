import {
  chatHref, checkHref, computerHref, gate, keyFromParam, mayOpen, movedTo, pagesFor, repoHref, type RepoPage,
} from './serverRoutes';

const ALL: RepoPage[] = ['claude', 'chat', 'checks', 'check', 'room', 'terminal', 'files', 'file', 'services', 'device'];
const ODD = 'aaaa@m1.my-app~';

describe('who may open what', () => {
  it('the owner every page', () => {
    expect(pagesFor('owner')).toEqual(ALL);
  });
  it.each(['tester', 'probe', undefined] as const)('%s the checks and the room only', (role) => {
    expect(ALL.filter((p) => mayOpen(role, p))).toEqual(['checks', 'check', 'room']);
  });
});

describe('addresses', () => {
  it('a repo, its pages and one check', () => {
    expect(repoHref('aaaa')).toBe('/repo/aaaa');
    expect(repoHref('aaaa', 'room')).toBe('/repo/aaaa/room');
    expect(repoHref('aaaa', 'terminal', { session: 'a b', none: undefined })).toBe('/repo/aaaa/terminal?session=a%20b');
    expect(checkHref('aaaa', 41)).toBe('/repo/aaaa/check/41');
    expect(computerHref('waiting.my-box.example.ts.net.7307')).toBe('/computer/waiting.my-box.example.ts.net.7307');
  });
  it('a chat has its own page, a terminal keeps its chat', () => {
    expect(chatHref('a', 'c_1a2b3c4d')).toBe('/repo/a/chat/c_1a2b3c4d');
    expect(chatHref('a', 'c_1', 'p 1')).toBe('/repo/a/chat/c_1?item=p%201');
    expect(chatHref('a', 'ba49ae64424c', 'r')).toBe('/repo/a/claude/ba49ae64424c?item=r');
  });
  it.each([ODD, 'fd7a::1:7317', 'box.example.ts.net:7317', '100.64.0.7:7317'])('carry the key %s there and back', (key) => {
    const segment = repoHref(key, 'checks').split('/')[2];
    expect(segment).toBe(encodeURIComponent(key));
    expect(keyFromParam(segment)).toBe(key);
    expect(keyFromParam(key)).toBe(key);
  });
  it('a param that is an array, missing, or decoded already', () => {
    expect(keyFromParam(['a', 'b'])).toBe('a');
    expect(keyFromParam(undefined)).toBeNull();
    expect(keyFromParam('')).toBeNull();
    expect(keyFromParam('100%')).toBe('100%');
  });
});

describe('addresses of app 1.0.0', () => {
  const k = encodeURIComponent(ODD);
  it.each([
    ['/home', '/'],
    ['/inbox', '/'],
    [`/inbox?server=${k}`, `/repo/${k}/claude`],
    [`/server/${k}`, `/repo/${k}`],
    // The router may hand the key over decoded.
    [`/server/${ODD}/queue`, `/repo/${k}/checks`],
    [`/server/${k}/shells`, `/repo/${k}/terminal`],
    [`/server/${k}/devices`, `/repo/${k}/device`],
    [`/server/${k}/room`, `/repo/${k}/room`],
    [`/server/${k}/services`, `/repo/${k}/services`],
    [`/server/${k}/files?prefix=src%2Fa&checkout=%2Fwt`, `/repo/${k}/files?prefix=src%2Fa&checkout=%2Fwt`],
    [`/file?server=${k}&latest=1`, `/repo/${k}/file?latest=1`],
    [`/file?server=${k}&path=a%20b.ts&checkout=%2Fwt`, `/repo/${k}/file?path=a%20b.ts&checkout=%2Fwt`],
    ['/file?latest=1', '/'],
    [`/server/${k}/nonsense`, `/repo/${k}`],
    ['/check/41', '/'],
    ['/nonsense', '/'],
    ['/server', '/'],
  ])('%s leads to %s', (old, now) => {
    expect(movedTo(old)).toBe(now);
  });
});

describe('gate', () => {
  const at = { known: true, off: false, role: 'owner' as const, noRole: false, ofComputer: true, status: 'ok' as const };
  it('shows a page to whoever may open it', () => {
    expect(gate('terminal', at)).toBe('show');
    expect(gate(null, at)).toBe('show');
    expect(gate('room', { ...at, role: 'tester' })).toBe('show');
  });
  it('a link to another page leads a tester or probe to the page of the repo', () => {
    for (const role of ['tester', 'probe'] as const) expect(gate('terminal', { ...at, role })).toBe('refused');
  });
  it.each([undefined, 'ok', 'offline', 'waiting', 'rejected'] as const)('refuses nobody whose role is not known yet, on their own or of a computer (%s)', (status) => {
    for (const ofComputer of [true, false]) {
      expect(gate('claude', { ...at, role: undefined, ofComputer, status })).toBe('connecting');
      expect(gate('claude', { ...at, role: undefined, noRole: true, ofComputer, status })).toBe('refused');
    }
  });
  it('waits while the role is on its way, and asks nothing of a repo that does not run', () => {
    expect(gate('terminal', { ...at, role: undefined })).toBe('connecting');
    expect(gate(null, { ...at, role: undefined })).toBe('connecting');
    expect(gate('checks', { ...at, role: undefined })).toBe('show');
    expect(gate('terminal', { ...at, off: true })).toBe('off');
    expect(gate('room', { ...at, role: undefined, off: true })).toBe('off');
  });
  it('a repo that is gone has no page', () => {
    expect(gate('room', { ...at, known: false })).toBe('gone');
  });
});
