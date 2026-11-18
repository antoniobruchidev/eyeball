import { ApiError } from './api';
import { checkEntry, failureLines, saveOutcomes, summarizeOutcomes, type PairOutcome } from './pairAll';
import type { Connection } from './types';

const conn: Connection & { repo: string } = { repo: 'api', host: 'devbox.ts.net', port: 7400, token: 't', secure: true, pair: 'p' };

describe('checkEntry', () => {
  it('is ready when connected and the server names its repo', async () => {
    const out = await checkEntry(conn, {
      connect: async () => ({ conn, list: {} as never }),
      getConfig: async () => ({ server_id: 's1', project: 'API' }),
    });
    expect(out).toEqual({ repo: 'api', state: 'ready', conn, id: 's1', project: 'API' });
  });
  it('is waiting when the owner has not approved the phone', async () => {
    const e = new ApiError('pending', 'pending');
    e.conn = conn;
    const out = await checkEntry(conn, { connect: async () => { throw e; }, getConfig: async () => ({}) });
    expect(out).toEqual({ repo: 'api', state: 'waiting', conn });
  });
  it('carries the message of an unreachable server', async () => {
    const out = await checkEntry(conn, {
      connect: async () => { throw new ApiError('unreachable', 'Cannot reach devbox.ts.net'); },
      getConfig: async () => ({}),
    });
    expect(out).toMatchObject({ state: 'error', message: expect.stringContaining('Cannot reach') });
  });
  it('asks for an update when the config has no identity', async () => {
    const out = await checkEntry(conn, { connect: async () => ({ conn, list: {} as never }), getConfig: async () => ({}) });
    expect(out).toMatchObject({ state: 'error', message: expect.stringMatching(/^Update eyeball on the computer/) });
  });
});

describe('summarizeOutcomes', () => {
  const ready = { repo: 'a', state: 'ready', conn, id: 's', project: 'A' } as PairOutcome;
  const waiting = { repo: 'b', state: 'waiting', conn } as PairOutcome;
  const error = { repo: 'c', state: 'error', message: 'x' } as PairOutcome;
  it('names each non-empty part', () => {
    expect(summarizeOutcomes([ready, ready, waiting, error])).toBe('2 added, 1 waiting for approval, 1 could not be reached');
  });
  it('omits zero parts', () => {
    expect(summarizeOutcomes([ready])).toBe('1 added');
    expect(summarizeOutcomes([waiting, error])).toBe('1 waiting for approval, 1 could not be reached');
  });
});

describe('saveOutcomes', () => {
  const ready = (repo: string): PairOutcome => ({ repo, state: 'ready', conn, id: repo, project: repo });
  it('turns a throwing add into that repo\'s failure and still saves the rest', async () => {
    const saved: string[] = [];
    const out = await saveOutcomes(
      [ready('a'), ready('b'), { repo: 'c', state: 'waiting', conn }, { repo: 'd', state: 'error', message: 'x' }],
      {
        add: async (s) => { if (s.id === 'a') throw new ApiError('server', 'disk full'); saved.push(s.id); },
        addPending: async () => { saved.push('pending'); },
        strip: (c) => c,
      },
    );
    expect(saved).toEqual(['b', 'pending']);
    expect(out.map((o) => o.state)).toEqual(['error', 'ready', 'waiting', 'error']);
    expect(failureLines(out)).toEqual(['a: disk full', 'd: x']);
  });
});
