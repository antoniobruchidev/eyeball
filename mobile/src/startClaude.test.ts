import type { AgentSession } from './api';
import { startClaude, whereToStart, type StartSteps } from './startClaude';

const shell = (id: string, over: Partial<AgentSession> = {}): AgentSession => ({ id, agent: null, exited: false, foreground_agent: null, at_prompt: true, label: null, handoff: null, ...over });
const claude = (id: string) => shell(id, { agent: 'claude', foreground_agent: 'claude', at_prompt: false });
const busy = (id: string) => shell(id, { at_prompt: false });

it('whereToStart: a terminal at its prompt, the one asked for first, never one where something runs', () => {
  expect(whereToStart([busy('a'), shell('b'), shell('c')])).toBe('b');
  expect(whereToStart([shell('b'), shell('c')], 'c')).toBe('c');
  expect(whereToStart([busy('a'), shell('x', { exited: true }), shell('s', { agent: 'claude' })])).toBeNull();
});

const steps = (lists: AgentSession[][], over: Partial<StartSteps> = {}) => {
  const s: { [K in keyof StartSteps]: jest.Mock } = { list: jest.fn(async () => (lists.length > 1 ? lists.shift()! : lists[0])), open: jest.fn(async () => shell('new') as AgentSession | null), type: jest.fn(async (_id: string, may: () => Promise<boolean>) => may()), ...(over as object) };
  return s;
};

it('types into the free terminal, after looking once more that it is free', async () => {
  const s = steps([[busy('a'), shell('b')]]);
  await expect(startClaude(s)).resolves.toBe('b');
  expect(s.open).not.toHaveBeenCalled();
  expect(s.type.mock.calls[0][0]).toBe('b');
  expect(s.list).toHaveBeenCalledTimes(2);
});
it('opens a new terminal where none is free', async () => {
  const s = steps([[busy('a')], [busy('a'), shell('new')]]);
  await expect(startClaude(s)).resolves.toBe('new');
  expect(s.type.mock.calls[0][0]).toBe('new');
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
  await expect(startClaude(steps([[shell('b')], [busy('b')]]))).rejects.toThrow('Something else was started in that terminal meanwhile. Nothing was done.');
});
it('the unlock was closed: nothing happened', async () => {
  await expect(startClaude(steps([[]], { open: async () => null }))).resolves.toBeNull();
  await expect(startClaude(steps([[shell('b')]], { type: async () => null }))).resolves.toBeNull();
});
