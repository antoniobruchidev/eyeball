import { parseConnectLink } from './connectLink';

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
