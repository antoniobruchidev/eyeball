import { allowedTab, keyFromParam, serverHref, tabsFor, type TabName, unreadYet } from './serverRoutes';

describe('tabsFor', () => {
  it('gives the owner all six tabs in order', () => {
    expect(tabsFor('owner')).toEqual(['queue', 'room', 'devices', 'files', 'services', 'shells']);
  });
  it('gives a tester, a probe and an unknown role the queue and the room only', () => {
    expect(tabsFor('tester')).toEqual(['queue', 'room']);
    expect(tabsFor('probe')).toEqual(['queue', 'room']);
    expect(tabsFor(undefined)).toEqual(['queue', 'room']);
  });
});

describe('serverHref and keyFromParam', () => {
  it('builds the server screen and its tabs', () => {
    expect(serverHref('aaaaaaaaaaaaaaaa')).toBe('/server/aaaaaaaaaaaaaaaa');
    expect(serverHref('aaaaaaaaaaaaaaaa', 'room')).toBe('/server/aaaaaaaaaaaaaaaa/room');
  });
  it('round-trips a host:port key', () => {
    const key = 'fd7a::1:7317';
    const href = serverHref(key, 'queue');
    expect(href).toBe(`/server/${encodeURIComponent(key)}/queue`);
    const segment = href.split('/')[2];
    expect(keyFromParam(segment)).toBe(key);
    expect(keyFromParam(encodeURIComponent(key))).toBe(key);
  });
  it('takes the first of an array and null for nothing', () => {
    expect(keyFromParam(['a', 'b'])).toBe('a');
    expect(keyFromParam(undefined)).toBeNull();
    expect(keyFromParam('')).toBeNull();
  });
  it('keeps a key that is already decoded', () => {
    expect(keyFromParam('box.tail.ts.net:7317')).toBe('box.tail.ts.net:7317');
    expect(keyFromParam('100%')).toBe('100%');
  });
});

describe('allowedTab', () => {
  const all: TabName[] = ['queue', 'room', 'devices', 'files', 'services', 'shells'];
  it('lets the owner into every tab', () => {
    for (const t of all) expect(allowedTab('owner', t)).toBe(true);
  });
  it.each(['tester', 'probe', undefined] as const)('lets %s into the queue and room only', (role) => {
    for (const t of all) expect(allowedTab(role, t)).toBe(t === 'queue' || t === 'room');
  });
  it('refuses a name that is no tab', () => {
    expect(allowedTab('owner', 'nope')).toBe(false);
  });
});

describe('unreadYet', () => {
  it('a tab a buzz opened waits for the role of a computer\'s repo, as the queue would take its place', () => {
    expect(unreadYet(undefined, true, undefined)).toBe(true);
    expect(unreadYet(undefined, true, 'ok')).toBe(true);
  });
  it('waits for nothing that may never come', () => {
    expect(unreadYet(undefined, true, 'offline')).toBe(false);
    expect(unreadYet(undefined, false, undefined)).toBe(false);
    expect(unreadYet('tester', true, 'ok')).toBe(false);
  });
});
