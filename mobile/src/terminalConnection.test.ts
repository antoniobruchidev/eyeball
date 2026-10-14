import { OVERFLOW_CHECK_MS, RECONNECT_MS, TerminalConnection, type SocketLike } from './terminalConnection';
import { MAX_PENDING_BYTES, TerminalStream } from './terminalStream';

class FakeSocket implements SocketLike {
  binaryType = '';
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  closed = false;
  close() { this.closed = true; }
}

function setup() {
  const stream = new TerminalStream();
  const sockets: FakeSocket[] = [];
  const statuses: string[] = [];
  const fetchTicket = jest.fn(async () => `t${sockets.length}`);
  const conn = new TerminalConnection({
    stream,
    fetchTicket,
    createSocket: () => { const s = new FakeSocket(); sockets.push(s); return s; },
    onStatus: (s) => statuses.push(s),
  });
  const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };
  const overflow = () => {
    stream.pushBytes(new Uint8Array(MAX_PENDING_BYTES).buffer as ArrayBuffer);
    stream.pushBytes(new Uint8Array(1).buffer as ArrayBuffer);
  };
  return { stream, sockets, statuses, fetchTicket, conn, flush, overflow };
}

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

describe('TerminalConnection', () => {
  it('(a) an overflow while a retry is pending opens exactly one new socket', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.sockets[0].onclose!({ code: 1006 });
    t.overflow();
    await jest.advanceTimersByTimeAsync(OVERFLOW_CHECK_MS * 2);
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 2);
    expect(t.sockets).toHaveLength(2);
    t.conn.stop();
  });

  it('overflow with a live socket closes it and reattaches once', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.overflow();
    await jest.advanceTimersByTimeAsync(OVERFLOW_CHECK_MS);
    expect(t.sockets[0].closed).toBe(true);
    expect(t.sockets).toHaveLength(2);
    expect(t.stream.overflowed).toBe(false);
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 3);
    expect(t.sockets).toHaveLength(2);
    t.conn.stop();
  });

  it('(b) an exit frame then an overflow does not reopen', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.sockets[0].onmessage!({ data: JSON.stringify({ exit: { status: 0 } }) });
    t.overflow();
    await jest.advanceTimersByTimeAsync(OVERFLOW_CHECK_MS * 2);
    t.sockets[0].onclose!({ code: 1000 });
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 3);
    expect(t.sockets).toHaveLength(1);
    expect(t.statuses[t.statuses.length - 1]).toBe('ended');
    t.conn.stop();
  });

  it('(c) a 1008 ends in error and never reopens, even if overflowed', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.overflow();
    t.sockets[0].onclose!({ code: 1008 });
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 3);
    expect(t.sockets).toHaveLength(1);
    expect(t.statuses[t.statuses.length - 1]).toBe('error');
    t.conn.stop();
  });

  it('(d) a 1006 reconnects exactly once after the delay with a new ticket', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.sockets[0].onclose!({ code: 1006 });
    await jest.advanceTimersByTimeAsync(RECONNECT_MS - 1);
    expect(t.sockets).toHaveLength(1);
    await jest.advanceTimersByTimeAsync(1);
    expect(t.sockets).toHaveLength(2);
    expect(t.fetchTicket).toHaveBeenCalledTimes(2);
    t.conn.stop();
  });

  it('(e) a replaced socket is inert', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.overflow();
    await jest.advanceTimersByTimeAsync(OVERFLOW_CHECK_MS);
    const [old] = t.sockets;
    const before = t.statuses.length;
    old.onopen!();
    old.onmessage!({ data: new Uint8Array([65]).buffer });
    old.onclose!({ code: 1008 });
    expect(t.statuses).toHaveLength(before);
    expect(t.stream.take().data).toBe('');
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 3);
    expect(t.sockets).toHaveLength(2);
    t.conn.stop();
  });

  it('(f) stop closes the socket and leaves no timers', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.conn.stop();
    expect(t.sockets[0].closed).toBe(true);
    expect(jest.getTimerCount()).toBe(0);
  });

  it('(f) stop clears a pending retry', async () => {
    const t = setup();
    t.conn.start(); await t.flush();
    t.sockets[0].onclose!({ code: 1006 });
    t.conn.stop();
    expect(jest.getTimerCount()).toBe(0);
    await jest.advanceTimersByTimeAsync(RECONNECT_MS * 3);
    expect(t.sockets).toHaveLength(1);
  });
});
