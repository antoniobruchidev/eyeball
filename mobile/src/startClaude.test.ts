import type { AgentSession } from './api';
import { ApiError } from './api';
import { startClaude, type StartSteps } from './startClaude';

const KEY = 'repo';
let mark = 0;
beforeEach(() => { mark += 1; });
const key = () => `${KEY}${mark}`;

const shell = (id: string, over: Partial<AgentSession> = {}): AgentSession => ({ id, agent: null, exited: false, foreground_agent: null, at_prompt: true, label: null, handoff: null, ...over });
const claude = (id: string) => shell(id, { agent: 'claude', foreground_agent: 'claude', at_prompt: false });
const busy = (id: string) => shell(id, { at_prompt: false });

const steps = (lists: AgentSession[][], over: Partial<StartSteps> = {}) => {
  const s: { [K in keyof StartSteps]: jest.Mock } = { list: jest.fn(async () => (lists.length > 1 ? lists.shift()! : lists[0])), open: jest.fn(async () => shell('new') as AgentSession | null), type: jest.fn(async (_id: string, may: () => Promise<boolean>) => may()), ...(over as object) };
  return s;
};

it('opens a new terminal, although one waits at its prompt: somebody may have begun a line there', async () => {
  const s = steps([[busy('a'), shell('b')], [busy('a'), shell('b'), shell('new')]]);
  await expect(startClaude(key(), s)).resolves.toBe('new');
  expect(s.type).toHaveBeenCalledTimes(1);
  expect(s.type.mock.calls[0].slice(0, 1)).toEqual(['new']);
  expect(s.type.mock.calls[0][2]).toBe(false);
  expect(s.list).toHaveBeenCalledTimes(2);
});
it('types into the terminal that was picked, and never into another because that one is not free', async () => {
  const s = steps([[shell('b'), shell('c')]]);
  await expect(startClaude(key(), s, 'c')).resolves.toBe('c');
  expect(s.open).not.toHaveBeenCalled();
  expect(s.type.mock.calls[0][0]).toBe('c');
  expect(s.type.mock.calls[0][2]).toBe(true);
  const taken = steps([[shell('b'), busy('c')]]);
  await expect(startClaude(key(), taken, 'c')).rejects.toThrow('Something else was started in that terminal meanwhile. Nothing was done.');
  expect([taken.open.mock.calls, taken.type.mock.calls]).toEqual([[], []]);
});
it('where Claude runs by now, that is the one, and nothing is typed', async () => {
  const s = steps([[claude('c'), shell('b')]]);
  await expect(startClaude(key(), s)).resolves.toBe('c');
  expect(s.type).not.toHaveBeenCalled();
});
it('Claude in another terminal is no reason not to start it in the one that was meant', async () => {
  const s = steps([[claude('c'), shell('b')]]);
  await expect(startClaude(key(), s, 'b')).resolves.toBe('b');
  expect(s.type.mock.calls[0][0]).toBe('b');
});
it('something was started there in the meantime: nothing is typed, and it says so', async () => {
  await expect(startClaude(key(), steps([[shell('b')], [busy('b')]]), 'b')).rejects.toThrow('Something else was started in that terminal meanwhile. Nothing was done.');
});
it('the unlock was closed: nothing happened', async () => {
  await expect(startClaude(key(), steps([[]], { open: async () => null }))).resolves.toBeNull();
  await expect(startClaude(key(), steps([[shell('b')]], { type: async () => null }), 'b')).resolves.toBeNull();
});

describe('a new terminal in which Claude could not be started', () => {
  const lost = () => { throw new Error('The terminal could not be reached. Nothing was typed into it.'); };
  it('says that it stands there, and the next try goes on in it', async () => {
    const s = steps([[shell('b')], [shell('b'), shell('new')]]);
    s.type.mockImplementationOnce(async () => lost());
    await expect(startClaude(key(), s)).rejects.toThrow('The terminal could not be reached. Nothing was typed into it. A new terminal was opened for Claude; Start Claude goes on in that one.');
    await expect(startClaude(key(), s)).resolves.toBe('new');
    expect(s.open).toHaveBeenCalledTimes(1);
    // It has done its service.
    await startClaude(key(), s);
    expect(s.open).toHaveBeenCalledTimes(2);
  });
  it('the unlock was closed in between, or the computer refused: the same', async () => {
    const s = steps([[shell('new')]]);
    s.type.mockResolvedValueOnce(null);
    await expect(startClaude(key(), s)).resolves.toBeNull();
    s.type.mockRejectedValueOnce(new ApiError('unreachable', 'x'));
    await expect(startClaude(key(), s)).rejects.toThrow('A new terminal was opened for Claude');
    expect(s.open).toHaveBeenCalledTimes(1);
  });
  it.each([['has something running', busy('new')], ['is gone', shell('other')], ['is looked at by somebody, who may have typed', shell('new', { clients: 1 })]])('is left alone if it %s', async (_why, then) => {
    const s = steps([[], [then], [shell('new')]]);
    s.type.mockImplementationOnce(async () => lost());
    await expect(startClaude(key(), s)).rejects.toThrow();
    await startClaude(key(), s);
    expect(s.open).toHaveBeenCalledTimes(2);
  });
  it('something else was started in it: says so, and does not say that nothing was done', async () => {
    await expect(startClaude(key(), steps([[], [busy('new')]]))).rejects.toThrow('Something else was started in the new terminal meanwhile, so Claude was not.');
  });
});
