import { ApiError } from './api';
import type { ComputerView, RepoState } from './computers';
import type { Stopped } from './managerApi';
import { endsText, failureText, logEnd, powerFor, removeComputerText, removeRepoText, runPower, type Open, type PowerAction } from './repoPower';

const box = (over: Partial<Pick<ComputerView, 'name' | 'status' | 'terminalLock'>> = {}) => ({ name: 'my-box', status: 'ok' as const, terminalLock: 'required' as const, ...over });

describe('powerFor', () => {
  const may = (state: RepoState) => powerFor(state, box()).actions;
  it('offers what fits the state on the list', () => {
    expect(may('running')).toEqual(['restart', 'stop']);
    expect(may('stopped')).toEqual(['start']);
    expect(may('failed')).toEqual(['start']);
    expect(may('starting')).toEqual([]);
    expect(may('missing')).toEqual([]);
    expect(may('not_set_up')).toEqual([]);
  });
  it('one started elsewhere can not be stopped here, and says so', () => {
    expect(powerFor('running_elsewhere', box())).toEqual({ actions: [], why: expect.stringMatching(/started outside the repo manager/) });
  });
  it('without a terminal password it says how to set one', () => {
    expect(powerFor('running', box({ terminalLock: 'no_password' }))).toEqual({ actions: [], why: expect.stringContaining('eyeball terminal-password') });
  });
  it('offers nothing while the computer does not answer', () => {
    expect(powerFor('running', box({ status: 'offline' }))).toEqual({ actions: [], why: 'my-box does not answer, so this repo cannot be stopped or restarted now.' });
    expect(powerFor('stopped', box({ status: 'offline' })).why).toBe('my-box does not answer, so this repo cannot be started now.');
  });
});

describe('what ends', () => {
  const t = (terminals: number, chats = 0) => ({ terminals, chats });
  it('names the terminals and Claude in them', () => {
    expect(endsText('stop', 'my-app', t(1))).toEqual({ title: 'Stop my-app?', body: 'Its open terminal ends, and Claude if it runs there.', button: 'Stop' });
    expect(endsText('restart', 'my-app', t(3))).toEqual({ title: 'Restart my-app?', body: 'Its 3 open terminals end, and Claude if it runs there.', button: 'Restart' });
    expect(endsText('stop', 'my-app', t(0)).body).toBe('No terminal or chat is open. Testers can’t reach it until you start it again.');
    expect(endsText('restart', 'my-app', t(0)).body).toBe('No terminal or chat is open. It is back in a moment.');
    expect(endsText('stop', 'my-app', null).body).toMatch(/not known whether terminals or chats.*Any that are open end/);
  });
  it('names running chats too', () => {
    expect(endsText('stop', 'my-app', t(0, 1)).body).toBe('Its running chat ends.');
    expect(endsText('stop', 'my-app', t(0, 2)).body).toBe('Its 2 running chats end.');
    expect(endsText('stop', 'my-app', t(2, 1)).body).toBe('1 chat and 2 open terminals end, and Claude if it runs in a terminal.');
    expect(endsText('restart', 'my-app', t(1, 2)).body).toBe('2 chats and 1 open terminal end, and Claude if it runs in a terminal.');
  });
  it('of the count of the manager, which is of both, it names both', () => {
    expect(endsText('stop', 'my-app', 1).body).toBe('1 terminal or chat is open there and ends, and Claude if it runs in a terminal.');
    expect(endsText('stop', 'my-app', 3).body).toBe('3 terminals and chats are open there and end, and Claude if it runs in a terminal.');
  });
  it('removing says what goes and what stays', () => {
    const c = removeComputerText('my-box', 3);
    expect(c.title).toBe('Remove my-box?');
    expect(c.body).toBe('It and its 3 repos leave this phone, and it no longer buzzes here. Nothing changes on the computer. To get it back, scan its code again.');
    expect(removeComputerText('my-box', 1).body).toContain('its 1 repo leave');
    expect(removeComputerText('my-box', 0).body).toMatch(/^It leaves this phone/);
    expect(removeRepoText('my-app').body).toBe('It leaves this phone, and it no longer buzzes here. Nothing changes on the computer. To get it back, connect to it again.');
  });
});

describe('failureText', () => {
  it('no answer in time is not a failure', () => {
    const late = new ApiError('unreachable', 'x');
    late.timedOut = true;
    expect(failureText(late)).toMatch(/has not answered yet/);
    expect(failureText(new ApiError('server', 'port in use'))).toBe('port in use');
  });
});

describe('logEnd', () => {
  it('is the last lines, without empty ones at the end', () => {
    expect(logEnd(['a', 'b', 'c', '', ' '], 2)).toBe('b\nc');
    expect(logEnd([], 2)).toBeNull();
    expect(logEnd([''], 2)).toBeNull();
  });
});

describe('runPower', () => {
  const steps = (answer: 'yes' | 'no', count: number | null, first: Stopped = { done: true }) => {
    const log: string[] = [];
    const end = (what: string) => async (confirm: boolean) => { log.push(`${what} ${confirm}`); return confirm ? { done: true as const } : first; };
    return {
      log,
      deps: {
        start: async () => { log.push('start'); }, stop: end('stop'), restart: end('restart'), count: async () => (count === null ? null : { terminals: 0, chats: count }),
        ask: async (open: Open | number | null) => { log.push(`ask ${open !== null && typeof open === 'object' ? open.terminals + open.chats : open}`); return answer === 'yes'; },
      },
    };
  };
  const run = async (action: PowerAction, ...of: Parameters<typeof steps>) => {
    const s = steps(...of);
    await runPower(action, s.deps);
    return s.log;
  };
  it('asks once before it stops or restarts, whatever is open', async () => {
    expect(await run('stop', 'yes', 2)).toEqual(['ask 2', 'stop true']);
    expect(await run('restart', 'yes', null)).toEqual(['ask null', 'restart true']);
    expect(await run('stop', 'yes', 0)).toEqual(['ask 0', 'stop false']);
  });
  it('a no leaves all as it is', async () => {
    expect(await run('restart', 'no', 0)).toEqual(['ask 0']);
  });
  it('asks again only if a terminal was opened since', async () => {
    expect(await run('stop', 'yes', 0, { done: false, sessions: 1 })).toEqual(['ask 0', 'stop false', 'ask 1', 'stop true']);
    expect(await run('stop', 'yes', 0, { done: false, sessions: null })).toEqual(['ask 0', 'stop false', 'stop true']);
  });
  it('asks nothing when it starts', async () => {
    expect(await run('start', 'no', 0)).toEqual(['start']);
  });
  it('a closed unlock sheet ends it there', async () => {
    const s = steps('yes', 0);
    await runPower('stop', { ...s.deps, stop: async () => { s.log.push('locked'); return null; } });
    expect(s.log).toEqual(['ask 0', 'locked']);
  });
});
