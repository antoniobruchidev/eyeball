import { runWhileForeground, type AppStateLike } from './foregroundConnection';
import { TerminalConnection } from './terminalConnection';
import { TerminalStream } from './terminalStream';

function fakeAppState(initial: string) {
  let handler: ((s: string) => void) | null = null;
  const state = {
    currentState: initial,
    addEventListener: jest.fn((_t: 'change', h: (s: string) => void) => {
      handler = h;
      return { remove: jest.fn(() => { handler = null; }) };
    }),
  };
  return { state: state as unknown as AppStateLike, set: (s: string) => { state.currentState = s; handler?.(s); }, hasHandler: () => handler !== null };
}

function factory() {
  const made: { start: jest.Mock; stop: jest.Mock }[] = [];
  return { made, make: () => { const c = { start: jest.fn(), stop: jest.fn() }; made.push(c); return c; } };
}

describe('runWhileForeground', () => {
  it('starts one connection now when the app is active', () => {
    const app = fakeAppState('active');
    const f = factory();
    runWhileForeground(f.make, app.state);
    expect(f.made).toHaveLength(1);
    expect(f.made[0].start).toHaveBeenCalledTimes(1);
  });

  it('stops the connection on background and starts exactly one fresh one on return', () => {
    const app = fakeAppState('active');
    const f = factory();
    runWhileForeground(f.make, app.state);
    app.set('background');
    expect(f.made[0].stop).toHaveBeenCalledTimes(1);
    expect(f.made).toHaveLength(1);
    app.set('active');
    expect(f.made).toHaveLength(2);
    expect(f.made[1].start).toHaveBeenCalledTimes(1);
    app.set('active');
    expect(f.made).toHaveLength(2);
  });

  it('keeps the connection through inactive (the iOS permission or control-centre overlay)', () => {
    const app = fakeAppState('active');
    const f = factory();
    runWhileForeground(f.make, app.state);
    app.set('inactive');
    expect(f.made[0].stop).not.toHaveBeenCalled();
    app.set('active');
    expect(f.made).toHaveLength(1);
  });

  it('waits for the foreground when it begins in the background', () => {
    const app = fakeAppState('background');
    const f = factory();
    runWhileForeground(f.make, app.state);
    expect(f.made).toHaveLength(0);
    app.set('active');
    expect(f.made).toHaveLength(1);
  });

  it('cleanup stops the live connection and ignores later changes', () => {
    const app = fakeAppState('active');
    const f = factory();
    const cleanup = runWhileForeground(f.make, app.state);
    cleanup();
    expect(f.made[0].stop).toHaveBeenCalledTimes(1);
    expect(app.hasHandler()).toBe(false);
    app.set('background');
    app.set('active');
    expect(f.made).toHaveLength(1);
  });
});

describe('with a real TerminalConnection', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it('background closes the socket and leaves no reconnect timer; active makes exactly one attempt', async () => {
    const sockets: { close: jest.Mock; onclose: ((e: { code: number }) => void) | null }[] = [];
    const app = fakeAppState('active');
    runWhileForeground(() => new TerminalConnection({
      stream: new TerminalStream(),
      fetchTicket: async () => 't',
      createSocket: () => {
        const s = { binaryType: '', onopen: null, onmessage: null, onclose: null, close: jest.fn() };
        sockets.push(s);
        return s;
      },
      onStatus: () => {},
    }), app.state);
    await jest.advanceTimersByTimeAsync(0);
    expect(sockets).toHaveLength(1);
    sockets[0].onclose?.({ code: 1006 }); // a drop schedules a reconnect timer
    app.set('background');
    await jest.advanceTimersByTimeAsync(60_000);
    expect(sockets).toHaveLength(1);
    expect(jest.getTimerCount()).toBe(0);
    app.set('active');
    await jest.advanceTimersByTimeAsync(0);
    expect(sockets).toHaveLength(2);
  });
});
