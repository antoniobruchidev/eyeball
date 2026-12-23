import { parseComputerLink, parseConnectLink, parsePairAllLink } from './connectLink';

describe('parseConnectLink', () => {
  it('keeps the pairing code, apart from the saved fields', () => {
    expect(parseConnectLink({ host: 'a.b', token: 't', pair: 'code9' })).toEqual({
      host: 'a.b', port: 7317, token: 't', pair: 'code9',
    });
  });
  it('ignores an empty or repeated pair', () => {
    expect(parseConnectLink({ host: 'a.b', token: 't', pair: '' })).toEqual({ host: 'a.b', port: 7317, token: 't' });
    expect(parseConnectLink({ host: 'a.b', token: 't', pair: ['x', 'y'] })).toEqual({ host: 'a.b', port: 7317, token: 't' });
  });
  it('reads a full link', () => {
    expect(parseConnectLink({ host: '192.168.1.5', port: '8000', secure: '1', token: 'abc' })).toEqual({
      host: '192.168.1.5', port: 8000, token: 'abc', secure: true,
    });
  });
  it('defaults the port and leaves the scheme open without secure', () => {
    expect(parseConnectLink({ host: 'box.local', token: 'abc' })).toEqual({ host: 'box.local', port: 7317, token: 'abc' });
  });
  it('secure=0 means plain http', () => {
    expect(parseConnectLink({ host: 'a.b', token: 't', secure: '0' })?.secure).toBe(false);
  });
  it('accepts a bare IPv6 host', () => {
    expect(parseConnectLink({ host: 'fd00::5', token: 't' })?.host).toBe('fd00::5');
  });
  it('is null without a token or host', () => {
    expect(parseConnectLink({ host: 'a.b' })).toBeNull();
    expect(parseConnectLink({ token: 't' })).toBeNull();
  });
  it('is null for a bad port or secure value', () => {
    expect(parseConnectLink({ host: 'a.b', token: 't', port: 'x' })).toBeNull();
    expect(parseConnectLink({ host: 'a.b', token: 't', port: '70000' })).toBeNull();
    expect(parseConnectLink({ host: 'a.b', token: 't', secure: 'yes' })).toBeNull();
  });
  it('is null for array params', () => {
    expect(parseConnectLink({ host: ['a', 'b'], token: 't' })).toBeNull();
    expect(parseConnectLink({ host: 'a.b', token: ['t'] })).toBeNull();
  });
});

describe('parsePairAllLink', () => {
  const b64url = (s: string) => Buffer.from(s, 'utf8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const list = [
    { repo: 'api', port: 7400, secure: true, token: 't1', pair: 'p1' },
    { repo: 'web', port: 7401, secure: false, token: 't2', pair: 'p2' },
  ];
  const link = (entries: unknown, host = 'devbox.ts.net') => ({ host, all: b64url(JSON.stringify(entries)) });

  it('reads every repo on the host', () => {
    expect(parsePairAllLink(link(list))).toEqual({
      host: 'devbox.ts.net',
      entries: [
        { repo: 'api', host: 'devbox.ts.net', port: 7400, secure: true, token: 't1', pair: 'p1' },
        { repo: 'web', host: 'devbox.ts.net', port: 7401, secure: false, token: 't2', pair: 'p2' },
      ],
    });
  });
  it('drops an entry with a bad port and keeps the rest', () => {
    const got = parsePairAllLink(link([{ ...list[0], port: 99999 }, list[1]]));
    expect(got?.entries.map((e) => e.repo)).toEqual(['web']);
  });
  it('is null for invalid base64, non-array JSON, or no valid entry', () => {
    expect(parsePairAllLink({ host: 'devbox.ts.net', all: '!!!' })).toBeNull();
    expect(parsePairAllLink(link({ repo: 'api' }))).toBeNull();
    expect(parsePairAllLink(link([{ repo: 'api', port: 0, secure: true, token: 't' }]))).toBeNull();
    expect(parsePairAllLink({ all: b64url('[]') })).toBeNull();
  });
  it('decodes a unicode escape in the repo name', () => {
    const raw = '[{"repo":"caf\\u00e8","port":7400,"secure":true,"token":"t","pair":"p"}]';
    expect(parsePairAllLink({ host: 'devbox.ts.net', all: b64url(raw) })?.entries[0].repo).toBe('cafè');
    const utf8 = '[{"repo":"cafè","port":7400,"secure":true,"token":"t","pair":"p"}]';
    expect(parsePairAllLink({ host: 'devbox.ts.net', all: b64url(utf8) })?.entries[0].repo).toBe('cafè');
  });
  it('accepts an IPv6 host', () => {
    expect(parsePairAllLink(link(list, 'fd7a::1'))?.entries[0].host).toBe('fd7a::1');
  });
});

describe('parseComputerLink', () => {
  const b64url = (s: string) => Buffer.from(s, 'utf8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const manager = { port: 7307, secure: true, token: 'tok-_1', pair: 'p1' };
  const link = (value: unknown, host: unknown = 'my-box.example.ts.net') => ({ host: host as string, manager: b64url(JSON.stringify(value)) });

  it('reads the manager, with the pairing code apart', () => {
    expect(parseComputerLink(link(manager))).toEqual({ host: 'my-box.example.ts.net', ...manager });
    expect(parseComputerLink(link({ ...manager, secure: false }, 'fd7a::7'))).toMatchObject({ host: 'fd7a::7', secure: false });
  });
  it('is null for a broken or partial code', () => {
    for (const value of [null, [], 'x', {}, { ...manager, port: 0 }, { ...manager, port: '7307' }, { ...manager, secure: undefined },
      { ...manager, token: '' }, { ...manager, token: 'a; eyeball_device=x' }, { ...manager, token: 'a\nb' }, { ...manager, pair: 7 }]) {
      expect(parseComputerLink(link(value))).toBeNull();
    }
    expect(parseComputerLink({ host: 'my-box', manager: '!!' })).toBeNull();
    expect(parseComputerLink({ host: 'my-box' })).toBeNull();
    expect(parseComputerLink({ manager: link(manager).manager })).toBeNull();
  });
  it('is null for a host that is more than a host', () => {
    for (const host of ['good@evil.example', 'evil.example/x', 'a b', '', ['a', 'b']]) expect(parseComputerLink(link(manager, host))).toBeNull();
  });
  it('is not mistaken for one of the older links, nor they for it', () => {
    expect(parseConnectLink(link(manager))).toBeNull();
    expect(parsePairAllLink(link(manager))).toBeNull();
    expect(parseComputerLink({ host: 'my-box', all: link([]).manager })).toBeNull();
  });
});
