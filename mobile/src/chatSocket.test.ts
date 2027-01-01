import { ApiError } from './api';
import { ChatLink, type ChatPhase, type SocketEvents } from './chatSocket';

const snapshot = { f: 'snapshot', state: { id: 'c_1' }, items: [], earlier: false };

function setup(unlock?: string) {
  const phases: ChatPhase[] = [];
  const frames: unknown[] = [];
  const sockets: { ticket: string; events: SocketEvents; closed: boolean }[] = [];
  const timers: { ms: number; run(): void; cancelled: boolean }[] = [];
  const tickets: { give(ticket: string): void; fail(e: unknown): void }[] = [];
  const broken = { socket: false };
  const link = new ChatLink({
    ticket: () => new Promise<string>((give, fail) => { tickets.push({ give, fail }); }),
    socket: (ticket, events) => {
      if (broken.socket) throw new Error('no socket');
      const socket = { ticket, events, closed: false };
      sockets.push(socket);
      return { close: () => { socket.closed = true; } };
    },
    later: (ms, run) => {
      const timer = { ms, run, cancelled: false };
      timers.push(timer);
      return () => { timer.cancelled = true; };
    },
    onFrame: (frame) => frames.push(frame),
    onPhase: (phase) => phases.push(phase),
  }, unlock);
  const settle = () => new Promise<void>((done) => setImmediate(done));
  const give = async () => { tickets[tickets.length - 1].give(`t${tickets.length}`); await settle(); };
  const fail = async (e: unknown) => { tickets[tickets.length - 1].fail(e); await settle(); };
  const socket = () => sockets[sockets.length - 1];
  const send = (frame: unknown) => socket().events.onMessage(typeof frame === 'string' ? frame : JSON.stringify(frame));
  const timer = () => timers[timers.length - 1];
  const phase = () => phases[phases.length - 1];
  return { broken, link, phases, phase, frames, sockets, socket, tickets, timers, timer, give, fail, send };
}

async function live(unlock?: string) {
  const s = setup(unlock);
  s.link.start();
  await s.give();
  s.send(snapshot);
  return s;
}

it('connects without any unlock, and is live after the snapshot', async () => {
  const s = setup();
  s.link.start();
  await s.give();
  expect(s.socket().ticket).toBe('t1');
  expect(s.phases).toEqual(['connecting']);
  s.send(snapshot);
  expect(s.phases).toEqual(['connecting', 'live']);
  expect(s.frames).toEqual([snapshot]);
});

it('a close by 4002 locks, and a new token connects again', async () => {
  const s = await live('a');
  s.socket().events.onClose(4002);
  expect(s.phase()).toBe('locked');
  expect(s.timers).toHaveLength(0);
  s.link.unlockChanged(undefined);
  expect(s.phase()).toBe('locked');
  s.link.unlockChanged('b');
  expect(s.phase()).toBe('connecting');
  await s.give();
  expect(s.sockets).toHaveLength(2);
});

it('a refusal of an unlock that is replaced meanwhile connects again', async () => {
  const s = await live('a');
  s.link.unlockChanged('b');
  s.socket().events.onClose(4002);
  expect(s.phases).not.toContain('locked');
  await s.give();
  expect(s.sockets).toHaveLength(2);
});

it('a ticket refused as locked waits for an unlock', async () => {
  const s = setup();
  s.link.start();
  await s.fail(new ApiError('locked', 'locked', 'locked'));
  expect(s.phase()).toBe('locked');
  expect(s.timers).toHaveLength(0);
  s.link.unlockChanged('a');
  await s.give();
  expect(s.sockets).toHaveLength(1);
});

it.each([1013, 1006, 1008, 1000])('retries after a close by %i after 1, 2, 5 and 5 seconds, and from 1 after a snapshot', async (code) => {
  const s = await live();
  for (const ms of [1000, 2000, 5000, 5000]) {
    s.socket().events.onClose(code);
    expect(s.phase()).toBe('away');
    expect(s.timer().ms).toBe(ms);
    s.timer().run();
    await s.give();
  }
  expect(s.phase()).toBe('away');
  s.send(snapshot);
  expect(s.phase()).toBe('live');
  s.socket().events.onClose(code);
  expect(s.timer().ms).toBe(1000);
});

it('a ticket that fails in another way is tried again', async () => {
  const s = setup();
  s.link.start();
  await s.fail(new ApiError('unreachable', "Can't reach h"));
  expect(s.phase()).toBe('away');
  expect(s.timer().ms).toBe(1000);
  s.timer().run();
  await s.fail(new ApiError('server', 'no'));
  expect(s.timer().ms).toBe(2000);
});

it('a ticket refused with 404 says that the chat is gone, and nothing is tried again', async () => {
  const s = setup();
  s.link.start();
  await s.fail(new ApiError('gone', 'There is no such chat.'));
  expect(s.phase()).toBe('gone');
  expect(s.timers).toHaveLength(0);
  s.link.pause();
  s.link.resume();
  expect(s.phase()).toBe('gone');
  expect(s.tickets).toHaveLength(1);
});

it('pause closes, and nothing connects until resume', async () => {
  const s = await live();
  s.link.pause();
  expect(s.socket().closed).toBe(true);
  expect(s.phase()).toBe('away');
  s.socket().events.onClose(1000);
  expect(s.timers).toHaveLength(0);
  expect(s.tickets).toHaveLength(1);
  s.link.resume();
  expect(s.phase()).toBe('connecting');
  await s.give();
  expect(s.sockets).toHaveLength(2);
  s.link.resume();
  expect(s.tickets).toHaveLength(2);
});

it('pause drops a retry that waits', async () => {
  const s = await live();
  s.socket().events.onClose(1006);
  s.link.pause();
  expect(s.timer().cancelled).toBe(true);
});

it('an unlock that arrives while paused connects only on resume', async () => {
  const s = await live('a');
  s.link.pause();
  s.link.unlockChanged(undefined);
  expect(s.phase()).toBe('locked');
  s.link.resume();
  expect(s.phase()).toBe('locked');
  s.link.pause();
  s.link.unlockChanged('b');
  expect(s.tickets).toHaveLength(1);
  expect(s.phase()).toBe('away');
  s.link.resume();
  expect(s.tickets).toHaveLength(2);
});

const ENDS: [string, (link: ChatLink) => void][] = [
  ['pause', (link) => link.pause()],
  ['dispose', (link) => link.dispose()],
  ['a lost unlock', (link) => link.unlockChanged(undefined)],
];

it.each(ENDS)('%s: a ticket that comes late opens nothing', async (_, end) => {
  const s = setup('a');
  s.link.start();
  end(s.link);
  await s.give();
  expect(s.sockets).toHaveLength(0);
});

it.each(ENDS)('%s: the socket closes, and its late frames and close do nothing', async (_, end) => {
  const s = await live('a');
  end(s.link);
  expect(s.socket().closed).toBe(true);
  const before = [...s.phases];
  s.send(snapshot);
  s.socket().events.onClose(1006);
  expect(s.frames).toHaveLength(1);
  expect(s.phases).toEqual(before);
  expect(s.timers).toHaveLength(0);
});

it('a frame of an earlier socket is dropped', async () => {
  const s = await live();
  const first = s.socket();
  first.events.onClose(1013);
  first.events.onMessage(JSON.stringify(snapshot));
  s.timer().run();
  await s.give();
  first.events.onMessage(JSON.stringify(snapshot));
  expect(s.frames).toHaveLength(1);
  expect(s.phase()).toBe('away');
});

it('a frame that is no JSON or of an unknown kind or shape changes nothing', async () => {
  const s = setup();
  s.link.start();
  await s.give();
  for (const bad of ['nonsense', 'null', '[]', '{}', { f: 'other' }, { f: 'snapshot' }, { f: 'snapshot', state: {}, items: 1 },
    { f: 'state', state: null }, { f: 'item' }, { f: 'piece', id: 'r' }]) s.send(bad);
  s.socket().events.onMessage(new ArrayBuffer(2));
  expect(s.frames).toEqual([]);
  expect(s.phases).toEqual(['connecting']);
});

it('items that could not be drawn change nothing', async () => {
  const s = await live();
  const item = { id: 'r', t: 'reply' };
  const bad = [null, 'x', {}, { id: 1, t: 'reply' }, { id: 'r' }, { id: 'q', t: 'question' }, { id: 'q', t: 'question', question: null }];
  for (const one of bad) {
    s.send({ f: 'snapshot', state: {}, items: [item, one], earlier: false });
    s.send({ f: 'item', item: one });
  }
  expect(s.frames).toEqual([snapshot]);
  // A kind that a newer server may have, and a question, pass.
  s.send({ f: 'item', item: { id: 'x', t: 'picture' } });
  s.send({ f: 'item', item: { id: 'q', t: 'question', question: { state: 'open' } } });
  expect(s.frames).toHaveLength(3);
});

it('a socket that can not be made is a lost connection', async () => {
  const s = setup();
  s.broken.socket = true;
  s.link.start();
  await s.give();
  expect(s.phase()).toBe('away');
  expect(s.timer().ms).toBe(1000);
  s.broken.socket = false;
  s.timer().run();
  await s.give();
  expect(s.sockets).toHaveLength(1);
});

it('after dispose nothing starts', async () => {
  const s = setup();
  s.link.dispose();
  s.link.start();
  s.link.resume();
  s.link.unlockChanged('a');
  expect(s.tickets).toHaveLength(0);
});
