import { sizeOf, typeOnce } from './quietTyping';
import type { ShellEvents } from './shellSocket';

function wire() {
  const seen = { sent: [] as string[], closed: 0, events: null as unknown as ShellEvents };
  const make = (events: ShellEvents) => { seen.events = events; return { open() {}, send: (t: string) => { seen.sent.push(t); }, close: () => { seen.closed += 1; } }; };
  return { seen, make };
}
const yes = async () => true;
beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

it('types once the terminal has drawn itself, and only then asks whether it may', async () => {
  const { seen, make } = wire();
  const may = jest.fn(yes);
  const done = typeOnce(make, 'go\r', may);
  seen.events.onOpen!();
  for (let i = 0; i < 5; i += 1) { await jest.advanceTimersByTimeAsync(200); seen.events.onBytes('x'); }
  expect(may).not.toHaveBeenCalled();
  await jest.advanceTimersByTimeAsync(1000);
  await expect(done).resolves.toBe(true);
  expect(seen).toMatchObject({ sent: ['go\r'], closed: 1 });
});
it('one that never falls silent is not waited for for ever', async () => {
  const { seen, make } = wire();
  const done = typeOnce(make, 'go\r', yes);
  seen.events.onOpen!();
  const noise = setInterval(() => seen.events.onBytes('x'), 100);
  await jest.advanceTimersByTimeAsync(4000);
  clearInterval(noise);
  await expect(done).resolves.toBe(true);
});
it('types nothing where it may not', async () => {
  const { seen, make } = wire();
  const done = typeOnce(make, 'go\r', async () => false);
  seen.events.onOpen!();
  await jest.advanceTimersByTimeAsync(1000);
  await expect(done).resolves.toBe(false);
  expect(seen).toMatchObject({ sent: [], closed: 1 });
});
it.each([['refused'], ['dropped']] as const)('a connection that ends (%s) or never opens is an error, and nothing is typed', async (end) => {
  const { seen, make } = wire();
  const done = expect(typeOnce(make, 'go\r', yes)).rejects.toThrow('The terminal could not be reached');
  seen.events.onEnd(end, null);
  await done;
  const never = expect(typeOnce(make, 'go\r', yes)).rejects.toThrow('The terminal could not be reached');
  await jest.advanceTimersByTimeAsync(11_000);
  await never;
  expect(seen.sent).toEqual([]);
});

it('a connection that breaks after the typing: nobody knows', async () => {
  const { seen, make } = wire();
  const done = expect(typeOnce(make, 'go\r', yes)).rejects.toThrow('It is not known whether Claude starts. Look in the terminal.');
  seen.events.onOpen!();
  await jest.advanceTimersByTimeAsync(350);
  expect(seen.sent).toEqual(['go\r']);
  seen.events.onEnd('dropped', null);
  await done;
});

describe('sizeOf: how large a terminal is, from only looking', () => {
  it('the first size it tells, and then it is left alone', async () => {
    const { seen, make } = wire();
    const size = sizeOf(make);
    seen.events.onOpen?.();
    seen.events.onBytes('x');
    seen.events.onSize!(200, 50);
    await expect(size).resolves.toEqual({ cols: 200, rows: 50 });
    expect(seen).toMatchObject({ sent: [], closed: 1 });
  });
  it('null where it does not tell', async () => {
    const { seen, make } = wire();
    const ended = sizeOf(make);
    seen.events.onEnd('refused', null);
    await expect(ended).resolves.toBeNull();
    const never = sizeOf(make);
    await jest.advanceTimersByTimeAsync(5000);
    await expect(never).resolves.toBeNull();
  });
});
