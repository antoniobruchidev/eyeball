import type { AgentSession } from './api';
import { startClaude, type StartSteps } from './startClaude';

const shell = (id: string, over: Partial<AgentSession> = {}): AgentSession => ({ id, agent: null, exited: false, foreground_agent: null, at_prompt: true, label: null, handoff: null, ...over });
const claude = (id: string) => shell(id, { agent: 'claude', foreground_agent: 'claude', at_prompt: false });
const busy = (id: string) => shell(id, { at_prompt: false });

const steps = (lists: AgentSession[][], over: Partial<StartSteps> = {}) => {
  const s: { [K in keyof StartSteps]: jest.Mock } = { list: jest.fn(async () => (lists.length > 1 ? lists.shift()! : lists[0])), open: jest.fn(async () => shell('new') as AgentSession | null), type: jest.fn(async (_id: string, may: () => Promise<boolean>) => may()), ...(over as object) };
  return s;
};

it('opens a new terminal, although one waits at its prompt: somebody may have begun a line there', async () => {
  const s = steps([[busy('a'), shell('b')], [busy('a'), shell('b'), shell('new')]]);
  await expect(startClaude(s)).resolves.toBe('new');
  expect(s.type).toHaveBeenCalledTimes(1);
  expect(s.type.mock.calls[0].slice(0, 1)).toEqual(['new']);
  expect(s.type.mock.calls[0][2]).toBe(false);
  expect(s.list).toHaveBeenCalledTimes(2);
});
it('types into the terminal that was picked, and never into another because that one is not free', async () => {
  const s = steps([[shell('b'), shell('c')]]);
  await expect(startClaude(s, 'c')).resolves.toBe('c');
  expect(s.open).not.toHaveBeenCalled();
  expect(s.type.mock.calls[0][0]).toBe('c');
  expect(s.type.mock.calls[0][2]).toBe(true);
  const taken = steps([[shell('b'), busy('c')]]);
  await expect(startClaude(taken, 'c')).rejects.toThrow('Something else was started in that terminal meanwhile. Nothing was done.');
  expect([taken.open.mock.calls, taken.type.mock.calls]).toEqual([[], []]);
});
it('where Claude runs by now, that is the one, and nothing is typed', async () => {
  const s = steps([[claude('c'), shell('b')]]);
  await expect(startClaude(s)).resolves.toBe('c');
  expect(s.type).not.toHaveBeenCalled();
});
it('Claude in another terminal is no reason not to start it in the one that was meant', async () => {
  const s = steps([[claude('c'), shell('b')]]);
  await expect(startClaude(s, 'b')).resolves.toBe('b');
  expect(s.type.mock.calls[0][0]).toBe('b');
});
it('something was started there in the meantime: nothing is typed, and it says so', async () => {
  await expect(startClaude(steps([[shell('b')], [busy('b')]]), 'b')).rejects.toThrow('Something else was started in that terminal meanwhile. Nothing was done.');
});
it('the unlock was closed: nothing happened', async () => {
  await expect(startClaude(steps([[]], { open: async () => null }))).resolves.toBeNull();
  await expect(startClaude(steps([[shell('b')]], { type: async () => null }), 'b')).resolves.toBeNull();
});
