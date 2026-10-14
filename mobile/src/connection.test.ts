import { DEFAULT_PORT, loadConnection, parseConnection, saveConnection } from './connection';

jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: jest.fn(async (key: string) => store.get(key) ?? null),
    setItemAsync: jest.fn(async (key: string, value: string) => {
      store.set(key, value);
    }),
  };
});

describe('parseConnection', () => {
  it('accepts a plain IP, port and token', () => {
    expect(parseConnection({ host: '192.168.1.5', port: '7317', token: 'abc' })).toEqual({
      ok: true,
      conn: { host: '192.168.1.5', port: 7317, token: 'abc' },
    });
  });

  it('strips a scheme, trailing slashes and surrounding spaces from the host', () => {
    const r = parseConnection({ host: '  http://192.168.1.5/ ', port: '7317', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: '192.168.1.5', port: 7317, token: 'abc', secure: false } });
  });

  it('rejects a host that carries its own port', () => {
    expect(parseConnection({ host: '192.168.1.5:7317', port: '', token: 'abc' })).toEqual({
      ok: false,
      error: 'Put the port in the Port field',
    });
  });

  it('keeps an IPv6 literal, dropping brackets', () => {
    const r = parseConnection({ host: '[fd00::5]', port: '7317', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: 'fd00::5', port: 7317, token: 'abc' } });
  });

  it('defaults a blank port to 7317', () => {
    const r = parseConnection({ host: '10.0.0.2', port: '  ', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: '10.0.0.2', port: DEFAULT_PORT, token: 'abc' } });
  });

  it.each(['0', '65536', '73a', '-1', '7317.5'])('rejects port %p', (port) => {
    expect(parseConnection({ host: '10.0.0.2', port, token: 'abc' })).toEqual({
      ok: false,
      error: 'Port must be a number from 1 to 65535',
    });
  });

  it('trims a pasted token, including a trailing newline', () => {
    const r = parseConnection({ host: '10.0.0.2', port: '7317', token: ' abc\n' });
    expect(r).toEqual({ ok: true, conn: { host: '10.0.0.2', port: 7317, token: 'abc' } });
  });

  it('requires a host and a token', () => {
    expect(parseConnection({ host: ' ', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Enter the host IP' });
    expect(parseConnection({ host: '10.0.0.2', port: '7317', token: ' ' })).toEqual({ ok: false, error: 'Enter the token' });
  });

  it('rejects a host with a path or inner spaces', () => {
    expect(parseConnection({ host: '10.0.0.2/x', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Host must be an IP address or name' });
    expect(parseConnection({ host: '10.0 .0.2', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Host must be an IP address or name' });
  });
});

describe('connection storage', () => {
  it('round-trips a saved connection', async () => {
    const conn = { host: '10.0.0.2', port: 7317, token: 'abc' };
    await saveConnection(conn);
    await expect(loadConnection()).resolves.toEqual(conn);
  });

  it('returns null for a corrupt stored value', async () => {
    const SecureStore = jest.requireMock('expo-secure-store');
    await SecureStore.setItemAsync('eyeball.connection', '{not json');
    await expect(loadConnection()).resolves.toBeNull();
    await SecureStore.setItemAsync('eyeball.connection', JSON.stringify({ host: 'x', port: '7317', token: 'y' }));
    await expect(loadConnection()).resolves.toBeNull();
  });
});

describe('scheme', () => {
  const base = { port: '', token: 't' };
  it('reads https:// as secure', () => {
    const parsed = parseConnection({ ...base, host: 'https://box.tail.ts.net' });
    expect(parsed.ok && parsed.conn.secure).toBe(true);
  });
  it('reads http:// as not secure', () => {
    const parsed = parseConnection({ ...base, host: 'http://10.0.0.2' });
    expect(parsed.ok && parsed.conn.secure).toBe(false);
  });
  it('leaves it unknown without a scheme', () => {
    const parsed = parseConnection({ ...base, host: '10.0.0.2' });
    expect(parsed.ok && parsed.conn.secure).toBeUndefined();
  });
});
