import type { Down } from './shellBridge';
import { endFor, ShellLink, ShellSocket, type LinkPhase, type ShellSocketOptions } from './shellSocket';

class FakeSocket {
  static instances: FakeSocket[] = [];
  readyState = 0;
  binaryType = 'blob';
  sent: unknown[] = [];
  closedWith: number[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  readonly args: unknown[];
  constructor(...args: unknown[]) {
    this.args = args;
    FakeSocket.instances.push(this);
  }
  send(data: unknown) { this.sent.push(data); }
  close(code?: number) { this.closedWith.push(code ?? 1000); this.readyState = 3; }
  // Server side of the fake.
  serverOpen() { this.readyState = 1; this.onopen?.(); }
  serverBytes(bytes: number[]) { this.onmessage?.({ data: new Uint8Array(bytes).buffer }); }
  serverText(text: string) { this.onmessage?.({ data: text }); }
  serverClose(code: number) { this.readyState = 3; this.onclose?.({ code }); }
}

const Impl = FakeSocket as unknown as ShellSocketOptions['WebSocketImpl'];

function make(over: Partial<ShellSocketOptions> = {}) {
  const onBytes = jest.fn();
  const onEnd = jest.fn();
  const s = new ShellSocket({
    url: 'wss://box.tail.ts.net:8443/api/terminal/ws?ticket=t1',
    headers: { cookie: 'eyeball_token=abc', origin: 'https://box.tail.ts.net:8443' },
    WebSocketImpl: Impl,
    onBytes,
    onEnd,
    ...over,
  });
  s.open();
  const ws = FakeSocket.instances[FakeSocket.instances.length - 1];
  return { s, ws, onBytes, onEnd };
}

const bytesOf = (data: unknown) => [...new Uint8Array(data as ArrayBuffer)];

beforeEach(() => { FakeSocket.instances = []; });

it('tells the size of the terminal where the computer says it', () => {
  const onSize = jest.fn();
  const { ws, onEnd } = make({ onSize });
  ws.onmessage!({ data: '{"size": {"cols": 200, "rows": 50}}' });
  ws.onmessage!({ data: '{"size": {"cols": "x"}}' });
  expect(onSize.mock.calls).toEqual([[200, 50]]);
  expect(onEnd).not.toHaveBeenCalled();
});

describe('endFor', () => {
  it('maps close codes, with a seen exit frame winning', () => {
    expect(endFor(1000, true)).toBe('exited');
    expect(endFor(4002, true)).toBe('exited');
    expect(endFor(4002, false)).toBe('locked');
    expect(endFor(1013, false)).toBe('evicted');
    expect(endFor(1008, false)).toBe('refused');
    expect(endFor(1000, false)).toBe('dropped');
    expect(endFor(1006, false)).toBe('dropped');
  });
});

describe('ShellSocket', () => {
  it('passes the headers as the third constructor argument and asks for array buffers', () => {
    const { ws } = make();
    expect(ws.args).toEqual([
      'wss://box.tail.ts.net:8443/api/terminal/ws?ticket=t1',
      undefined,
      { headers: { cookie: 'eyeball_token=abc', origin: 'https://box.tail.ts.net:8443' } },
    ]);
    expect(ws.binaryType).toBe('arraybuffer');
  });

  it('hands binary output on as base64', () => {
    const { ws, onBytes } = make();
    ws.serverOpen();
    ws.serverBytes([0x68, 0x69, 0x0a]);
    expect(onBytes).toHaveBeenCalledWith('aGkK');
  });

  it('reports an exit frame followed by a close as exited with its status', () => {
    const { ws, onEnd } = make();
    ws.serverOpen();
    ws.serverText('{"exit":{"status":0}}');
    expect(onEnd).not.toHaveBeenCalled();
    ws.serverClose(1000);
    expect(onEnd).toHaveBeenCalledTimes(1);
    expect(onEnd).toHaveBeenCalledWith('exited', 0);
  });

  it('4002 reports locked', () => {
    const { ws, onEnd } = make();
    ws.serverOpen();
    ws.serverClose(4002);
    expect(onEnd).toHaveBeenCalledWith('locked', null);
  });

  it('drops keystrokes before open and sends UTF-8 binary frames after', () => {
    const { s, ws } = make();
    s.send('é');
    expect(ws.sent).toEqual([]);
    ws.serverOpen();
    s.send('é');
    expect(ws.sent).toHaveLength(1);
    expect(ws.sent[0]).toBeInstanceOf(ArrayBuffer);
    expect(bytesOf(ws.sent[0])).toEqual([0xc3, 0xa9]);
  });

  it('remembers a resize made before open and sends it once on open', () => {
    const { s, ws } = make();
    s.resize(80, 24);
    expect(ws.sent).toEqual([]);
    ws.serverOpen();
    expect(ws.sent).toEqual(['{"resize":{"cols":80,"rows":24}}']);
    s.resize(100, 30);
    expect(ws.sent).toEqual(['{"resize":{"cols":80,"rows":24}}', '{"resize":{"cols":100,"rows":30}}']);
  });

  it('never calls back once closed, and closing twice is harmless', () => {
    const { s, ws, onBytes, onEnd } = make();
    ws.serverOpen();
    s.close();
    s.close();
    expect(ws.closedWith).toEqual([1000]);
    ws.serverBytes([0x41]);
    ws.serverClose(1000);
    expect(onBytes).not.toHaveBeenCalled();
    expect(onEnd).not.toHaveBeenCalled();
    s.send('x');
    expect(ws.sent).toEqual([]);
  });
});

describe('ShellLink', () => {
  function link(tickets: (string | null | Promise<string | null>)[] = ['t1', 't2', 't3', 't4'], unlock?: string) {
    const views: Down[] = [];
    const phases: LinkPhase[] = [];
    const onLocked = jest.fn();
    const onExited = jest.fn();
    let now = 1_000_000;
    const ticket = jest.fn(async (): Promise<string | null> => (tickets.length ? tickets.shift()! : 'tx'));
    const l = new ShellLink({
      ticket,
      socket: (t, events) => new ShellSocket({
        url: `wss://devbox:8443/api/terminal/ws?ticket=${t}`,
        headers: { cookie: 'c', origin: 'https://devbox:8443' },
        WebSocketImpl: Impl,
        ...events,
      }),
      view: (m) => views.push(m),
      onPhase: (p) => phases.push(p),
      onLocked,
      onExited,
      now: () => now,
    }, unlock);
    return { l, views, phases, onLocked, onExited, ticket, tick: (ms: number) => { now += ms; } };
  }
  const flush = () => new Promise((r) => setImmediate(r));
  const live = () => FakeSocket.instances.filter((w) => w.closedWith.length === 0 && w.readyState !== 3);

  it('clears the screen, opens one socket and forwards output, keys and size', async () => {
    const { l, views, phases } = link();
    l.resize(90, 30);
    l.attach();
    await flush();
    expect(FakeSocket.instances).toHaveLength(1);
    const ws = FakeSocket.instances[0];
    ws.serverOpen();
    expect(phases).toEqual(['attaching', 'open']);
    expect(ws.sent).toEqual(['{"resize":{"cols":90,"rows":30}}']);
    ws.serverBytes([0x41]);
    l.send('ls\r');
    expect(bytesOf(ws.sent[1])).toEqual([0x6c, 0x73, 0x0d]);
    expect(views).toEqual([{ t: 'clear' }, { t: 'out', b64: 'QQ==' }]);
  });

  it('closes the old socket before reattaching', async () => {
    const { l, ticket } = link();
    l.attach();
    await flush();
    const first = FakeSocket.instances[0];
    first.serverOpen();
    l.attach();
    // Closed synchronously, before the next ticket is even awaited.
    expect(first.closedWith).toEqual([1000]);
    expect(ticket).toHaveBeenCalledTimes(2);
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    expect(live()).toEqual([FakeSocket.instances[1]]);
  });

  it('a superseded ticket never opens a socket', async () => {
    let release: (t: string) => void = () => {};
    const slow = new Promise<string>((r) => { release = r; });
    const { l } = link([slow, 't2']);
    l.attach();
    l.attach();
    await flush();
    release('stale');
    await flush();
    expect(FakeSocket.instances).toHaveLength(1);
    expect(FakeSocket.instances[0].args[0]).toContain('ticket=t2');
  });

  it('4002 notes Locked, reports it once, and revives into exactly one socket', async () => {
    const { l, views, phases, onLocked } = link();
    l.attach();
    await flush();
    const first = FakeSocket.instances[0];
    first.serverOpen();
    first.serverClose(4002);
    expect(onLocked).toHaveBeenCalledTimes(1);
    expect(phases[phases.length - 1]).toBe('locked');
    expect(views[views.length - 1]).toEqual({ t: 'note', text: 'Locked' });
    // Two revive triggers (the ask resolving and the token coming back) still attach once.
    l.revive();
    l.revive();
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    const second = FakeSocket.instances[1];
    second.serverOpen();
    // The replay starts on a cleared screen, so nothing is doubled.
    expect(views[views.length - 1]).toEqual({ t: 'clear' });
    l.send('a');
    expect(first.sent).toEqual([]);
    expect(second.sent).toHaveLength(1);
    expect(onLocked).toHaveBeenCalledTimes(1);
  });

  describe('unlockChanged', () => {
    const withToken = (token: string | undefined, tickets?: (string | null | Promise<string | null>)[]) => link(tickets, token);

    it('losing the unlock closes an open shell and shows Locked without asking', async () => {
      const { l, views, phases, onLocked } = withToken('u1');
      l.attach();
      await flush();
      const ws = FakeSocket.instances[0];
      ws.serverOpen();
      l.unlockChanged(undefined);
      expect(ws.closedWith).toEqual([1000]);
      expect(live()).toEqual([]);
      expect(phases[phases.length - 1]).toBe('locked');
      expect(views[views.length - 1]).toEqual({ t: 'note', text: 'Locked' });
      expect(onLocked).not.toHaveBeenCalled();
      l.send('x');
      expect(ws.sent).toEqual([]);
      // A token arriving reattaches into one socket.
      l.unlockChanged('u2');
      await flush();
      expect(FakeSocket.instances).toHaveLength(2);
      expect(live()).toEqual([FakeSocket.instances[1]]);
    });

    it('losing the unlock while attaching drops the ticket in flight', async () => {
      let release: (t: string) => void = () => {};
      const slow = new Promise<string>((r) => { release = r; });
      const { l, phases } = withToken('u1', [slow]);
      l.attach();
      l.unlockChanged(undefined);
      release('late');
      await flush();
      expect(FakeSocket.instances).toHaveLength(0);
      expect(phases).toEqual(['attaching', 'locked']);
    });

    it('a host that never issues a token is untouched', async () => {
      const { l, phases } = withToken(undefined);
      l.attach();
      await flush();
      FakeSocket.instances[0].serverOpen();
      l.unlockChanged(undefined);
      expect(phases).toEqual(['attaching', 'open']);
      expect(live()).toHaveLength(1);
    });

    it('a loss the link expected (its own gate forgetting a refused token) does not close it', async () => {
      const { l, phases } = withToken('u1');
      l.attach();
      l.expectOwnLoss();
      l.unlockChanged(undefined);
      await flush();
      expect(phases).toEqual(['attaching']);
      expect(FakeSocket.instances).toHaveLength(1);
      // The expectation is spent: the next loss locks.
      l.unlockChanged('u2');
      l.unlockChanged(undefined);
      expect(phases[phases.length - 1]).toBe('locked');
    });

    it('a token arriving does nothing to a link that is not Locked', async () => {
      const { l, ticket } = withToken(undefined);
      l.attach();
      await flush();
      FakeSocket.instances[0].serverOpen();
      l.unlockChanged('u1');
      await flush();
      expect(ticket).toHaveBeenCalledTimes(1);
    });
  });

  it('a closed unlock sheet leaves the link locked without asking again', async () => {
    const { l, phases, onLocked } = link([null]);
    l.attach();
    await flush();
    expect(FakeSocket.instances).toHaveLength(0);
    expect(phases).toEqual(['attaching', 'locked']);
    expect(onLocked).not.toHaveBeenCalled();
  });

  it('a failed ticket notes the error and offers a reconnect', async () => {
    const views: Down[] = [];
    const phases: LinkPhase[] = [];
    const l = new ShellLink({
      ticket: async () => { throw new Error("Can't reach devbox:8443"); },
      socket: () => { throw new Error('unused'); },
      view: (m) => views.push(m),
      onPhase: (p) => phases.push(p),
      onLocked: jest.fn(),
      onExited: jest.fn(),
      now: () => 0,
    });
    l.attach();
    await flush();
    expect(phases).toEqual(['attaching', 'dropped']);
    expect(views[views.length - 1]).toEqual({ t: 'note', text: "[Can't reach devbox:8443]" });
  });

  it.each(['before', 'after'])('attaches again by itself when the connection was lost in the background, told %s the return', async (told) => {
    const { l, phases } = link();
    l.attach();
    await flush();
    FakeSocket.instances[0].serverOpen();
    if (told === 'before') FakeSocket.instances[0].serverClose(1006);
    l.appReturned(undefined);
    if (told === 'after') FakeSocket.instances[0].serverClose(1006);
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    FakeSocket.instances[1].serverOpen();
    expect(phases[phases.length - 1]).toBe('open');
  });

  it('on a return it tries once, and a drop long after one is not of it', async () => {
    const { l, phases, tick } = link();
    l.attach();
    await flush();
    FakeSocket.instances[0].serverOpen();
    l.appReturned(undefined);
    FakeSocket.instances[0].serverClose(1006);
    await flush();
    FakeSocket.instances[1].serverClose(1006);
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    expect(phases[phases.length - 1]).toBe('dropped');
    l.revive();
    await flush();
    FakeSocket.instances[2].serverOpen();
    l.appReturned(undefined);
    tick(10_000);
    FakeSocket.instances[2].serverClose(1006);
    await flush();
    expect(FakeSocket.instances).toHaveLength(3);
  });

  it.each([['locked', 4002], ['exited', null]] as const)('a return leaves one that is %s alone', async (phase, code) => {
    const { l, phases } = link();
    l.attach();
    await flush();
    FakeSocket.instances[0].serverOpen();
    if (code === null) FakeSocket.instances[0].serverText('{"exit":{"status":0}}');
    FakeSocket.instances[0].serverClose(code ?? 1000);
    l.appReturned(undefined);
    await flush();
    expect(phases[phases.length - 1]).toBe(phase);
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it('a return asks for nothing when the unlock went in the background', async () => {
    const { l, ticket } = link([], 'u1');
    l.attach();
    await flush();
    FakeSocket.instances[0].serverOpen();
    FakeSocket.instances[0].serverClose(1006);
    l.appReturned(undefined);
    await flush();
    expect(ticket).toHaveBeenCalledTimes(1);
    l.unlockChanged('u2');
    l.appReturned('u2');
    await flush();
    expect(ticket).toHaveBeenCalledTimes(2);
  });

  it('reattaches once after an eviction, and offers Reconnect on a second within 10 s', async () => {
    const { l, phases, tick } = link();
    l.attach();
    await flush();
    FakeSocket.instances[0].serverOpen();
    FakeSocket.instances[0].serverClose(1013);
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    FakeSocket.instances[1].serverOpen();
    tick(5_000);
    FakeSocket.instances[1].serverClose(1013);
    await flush();
    expect(FakeSocket.instances).toHaveLength(2);
    expect(phases[phases.length - 1]).toBe('reconnect');
    l.revive();
    await flush();
    expect(FakeSocket.instances).toHaveLength(3);
  });

  it('evictions further apart than 10 s each reattach on their own', async () => {
    const { l, tick } = link();
    l.attach();
    await flush();
    FakeSocket.instances[0].serverClose(1013);
    await flush();
    tick(11_000);
    FakeSocket.instances[1].serverClose(1013);
    await flush();
    expect(FakeSocket.instances).toHaveLength(3);
  });

  it('an exit notes the status and reports it', async () => {
    const { l, views, phases, onExited } = link();
    l.attach();
    await flush();
    const ws = FakeSocket.instances[0];
    ws.serverOpen();
    ws.serverText('{"exit":{"status":3}}');
    ws.serverClose(1000);
    expect(views[views.length - 1]).toEqual({ t: 'note', text: '[session exited with status 3]' });
    expect(phases[phases.length - 1]).toBe('exited');
    expect(onExited).toHaveBeenCalledWith(3);
    l.revive();
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it('dispose closes the socket and ignores a ticket still in flight', async () => {
    const { l } = link();
    l.attach();
    await flush();
    const ws = FakeSocket.instances[0];
    l.attach();
    l.dispose();
    await flush();
    expect(ws.closedWith).toEqual([1000]);
    expect(FakeSocket.instances).toHaveLength(1);
  });
});
