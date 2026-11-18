import { ApiError } from './api';
import { actionFor, runGated, servicePort } from './services';

describe('servicePort', () => {
  it('reads an explicit port, else the scheme default', () => {
    expect(servicePort('http://localhost:8000')).toBe(8000);
    expect(servicePort('https://x')).toBe(443);
    expect(servicePort('http://x')).toBe(80);
  });
  it('is null for nothing or garbage', () => {
    expect(servicePort(null)).toBeNull();
    expect(servicePort('not a url')).toBeNull();
    expect(servicePort('')).toBeNull();
  });
});

describe('actionFor', () => {
  it('stops what runs and starts what does not', () => {
    expect(actionFor('up')).toBe('stop');
    expect(actionFor('starting')).toBe('stop');
    expect(actionFor('down')).toBe('start');
    expect(actionFor('exited')).toBe('start');
  });
});

describe('runGated', () => {
  const deps = (tokens: (string | undefined)[], answer: boolean) => {
    const forget = jest.fn();
    const ask = jest.fn(async () => answer);
    const token = jest.fn(() => tokens.shift());
    return { forget, ask, deps: { token, forget, ask } };
  };

  it('passes the current token and returns the result', async () => {
    const { deps: d, ask } = deps(['t1'], true);
    const call = jest.fn(async (u?: string) => `ok:${u}`);
    await expect(runGated(call, d)).resolves.toBe('ok:t1');
    expect(ask).not.toHaveBeenCalled();
  });

  it('on a locked refusal forgets, asks, and retries once with the new token', async () => {
    const { deps: d, forget, ask } = deps(['old', 'new'], true);
    const call = jest.fn(async (u?: string) => {
      if (u === 'old') throw new ApiError('locked', 'locked');
      return `ok:${u}`;
    });
    await expect(runGated(call, d)).resolves.toBe('ok:new');
    expect(call).toHaveBeenCalledTimes(2);
    expect(forget).toHaveBeenCalledTimes(1);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('returns null without retrying when the sheet is closed', async () => {
    const { deps: d, forget } = deps(['old'], false);
    const call = jest.fn(async () => { throw new ApiError('locked', 'locked'); });
    await expect(runGated(call, d)).resolves.toBeNull();
    expect(call).toHaveBeenCalledTimes(1);
    expect(forget).toHaveBeenCalledTimes(1);
  });

  it('retries only once', async () => {
    const { deps: d } = deps(['a', 'b'], true);
    const call = jest.fn(async () => { throw new ApiError('locked', 'still locked'); });
    await expect(runGated(call, d)).rejects.toThrow('still locked');
    expect(call).toHaveBeenCalledTimes(2);
  });

  it('shows, rather than asks about, a refusal an unlock cannot fix', async () => {
    for (const [reason, message] of [
      ['no_password', 'Set a terminal password on the computer first: eyeball terminal-password'],
      ['locked_out', 'Too many wrong passwords: try again later'],
    ] as const) {
      const { deps: d, ask, forget } = deps(['t'], true);
      const call = jest.fn(async () => { throw new ApiError('locked', message, reason); });
      await expect(runGated(call, d)).rejects.toThrow(message);
      expect(call).toHaveBeenCalledTimes(1);
      expect(ask).not.toHaveBeenCalled();
      expect(forget).not.toHaveBeenCalled();
    }
  });

  it('asks on a plain locked refusal that carries its reason', async () => {
    const { deps: d, ask } = deps(['old', 'new'], true);
    const call = jest.fn(async (u?: string) => {
      if (u === 'old') throw new ApiError('locked', 'The terminal is locked', 'locked');
      return `ok:${u}`;
    });
    await expect(runGated(call, d)).resolves.toBe('ok:new');
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('propagates any other error', async () => {
    const { deps: d, ask } = deps(['t'], true);
    const call = jest.fn(async () => { throw new ApiError('server', 'boom'); });
    await expect(runGated(call, d)).rejects.toThrow('boom');
    expect(ask).not.toHaveBeenCalled();
  });
});
