import { ApiError } from './api';
import type { ComputerView, RepoState } from './computers';
import { endsText, failureText, logEnd, powerFor, removeComputerText, removeRepoText, runPower } from './repoPower';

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
  it('names the terminals and Claude in them', () => {
    expect(endsText('stop', 'my-app', 1)).toEqual({ title: 'Stop my-app?', body: 'Its open terminal ends, and Claude if it runs there.', button: 'Stop' });
    expect(endsText('restart', 'my-app', 3)).toEqual({ title: 'Restart my-app?', body: 'Its 3 open terminals end, and Claude if it runs there.', button: 'Restart' });
    expect(endsText('stop', 'my-app', null).body).toMatch(/not known.*Any that are open end/);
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
  const steps = (answer: 'yes' | 'no', first: { done: true } | { done: false; sessions: number | null }) => {
    const log: string[] = [];
    return {
      log,
      deps: {
        start: async () => { log.push('start'); },
        stop: async (confirm: boolean) => { log.push(`stop ${confirm}`); return confirm ? { done: true as const } : first; },
        restart: async (confirm: boolean) => { log.push(`restart ${confirm}`); return confirm ? { done: true as const } : first; },
        ask: async (sessions: number | null) => { log.push(`ask ${sessions}`); return answer === 'yes'; },
      },
    };
  };
  it('stops only after the person has read what ends', async () => {
    const yes = steps('yes', { done: false, sessions: 2 });
    await runPower('stop', yes.deps);
    expect(yes.log).toEqual(['stop false', 'ask 2', 'stop true']);
    const no = steps('no', { done: false, sessions: null });
    await runPower('restart', no.deps);
    expect(no.log).toEqual(['restart false', 'ask null']);
  });
  it('asks nothing when nothing ends, or when it starts', async () => {
    const s = steps('no', { done: true });
    await runPower('stop', s.deps);
    await runPower('start', s.deps);
    expect(s.log).toEqual(['stop false', 'start']);
  });
  it('a closed unlock sheet ends it there', async () => {
    const s = steps('yes', { done: true });
    await runPower('stop', { ...s.deps, stop: async () => { s.log.push('locked'); return null; } });
    expect(s.log).toEqual(['locked']);
  });
});
