import { ApiError } from './api';
import type { InboxItem } from './api';
import { isCurrent, needsConfig, pollFailure, summarize, withInbox, withRoom, type PollResult, type ServerSummary } from './serverStatus';
import { removeServer, upsertServer, type Server } from './servers';

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const ID_A = 'aaaaaaaaaaaaaaaa';
const ID_B = 'bbbbbbbbbbbbbbbb';
const list: Server[] = [
  { id: ID_A, project: 'alpha', conn },
  { id: ID_B, project: 'beta', conn: { ...conn, host: '10.0.0.3' } },
];

const item = (id: string): InboxItem => ({
  id, kind: 'reply', session_id: null, created_at: '', first_line: '', message: null, path: null, checkout: null, reason: null, is_dir: false,
});
const was: ServerSummary = { status: 'ok', pending: 4, first: 'Pay button', items: [item('r1')], room: 3, seenAt: 1000 };
const nothing = { pending: 0, first: null, items: [], room: 0, seenAt: 0 };

describe('summarize', () => {
  it('a successful poll is ok with its count and first check, and keeps the rest', () => {
    expect(summarize(undefined, { ok: true, pending: 3, first: 'A' }, 5000)).toEqual({ ...nothing, status: 'ok', pending: 3, first: 'A', seenAt: 5000 });
    expect(summarize(was, { ok: true, pending: 0, first: null }, 5000)).toEqual({ ...was, pending: 0, first: null, seenAt: 5000 });
  });
  it('a repo that does not answer keeps what was known, and when that was', () => {
    const missed = { ...was, missed: true as const };
    expect(summarize(missed, { ok: false, kind: 'unreachable' }, 5000)).toEqual({ ...missed, status: 'offline' });
    expect(summarize(undefined, { ok: false, kind: 'unreachable' }, 5000)).toEqual({ ...nothing, status: 'offline' });
  });
  it.each([['pending', 'waiting'], ['denied', 'denied'], ['unauthorized', 'rejected']] as const)('a phone turned away (%s) sees no checks', (kind, status) => {
    expect(summarize(was, { ok: false, kind }, 5000)).toEqual({ ...was, status, pending: 0, first: null });
  });
  it('an error on the computer keeps what was known, or is offline when nothing was', () => {
    expect(summarize(was, { ok: false, kind: 'other' }, 5000)).toBe(was);
    expect(summarize(undefined, { ok: false, kind: 'other' }, 5000)).toEqual({ ...nothing, status: 'offline' });
  });
});

describe('inbox and room', () => {
  it('each sets only its own part, and never the status', () => {
    const off: ServerSummary = { ...was, status: 'offline' };
    expect(withRoom(off, 4)).toEqual({ ...off, room: 4 });
    expect(withInbox(off, [])).toEqual({ ...off, items: [] });
  });
  it('an answer before any task poll means it is up', () => {
    expect(withRoom(undefined, 1)).toEqual({ ...nothing, status: 'ok', room: 1 });
    expect(withInbox(undefined, was.items)).toEqual({ ...nothing, status: 'ok', items: was.items });
  });
});

describe('pollFailure', () => {
  it('tells pending and denied apart', () => {
    expect(pollFailure(new ApiError('pending', 'x'))).toEqual({ ok: false, kind: 'pending' });
    expect(pollFailure(new ApiError('denied', 'x'))).toEqual({ ok: false, kind: 'denied' });
  });
  it('maps API errors to the kinds summarize reads', () => {
    expect(pollFailure(new ApiError('unauthorized', 'x'))).toEqual({ ok: false, kind: 'unauthorized' });
    expect(pollFailure(new ApiError('unreachable', 'x'))).toEqual({ ok: false, kind: 'unreachable' });
    expect(pollFailure(new ApiError('server', 'x'))).toEqual({ ok: false, kind: 'other' });
    expect(pollFailure(new Error('x'))).toEqual({ ok: false, kind: 'other' });
  });
});

describe('isCurrent', () => {
  it('keeps a poll whose server is still listed and nothing changed since it started', () => {
    expect(isCurrent(5, list, ID_A, 5)).toBe(true);
  });
  it('discards a poll started before remove(id)', () => {   // Review Focus 4
    const started = 5;
    const after = removeServer(list, ID_A);
    expect(isCurrent(started, after, ID_A, started + 1)).toBe(false);
  });
  it('discards a poll for a server removed and added back while it was in flight', () => {
    const started = 5;
    const readded = upsertServer(removeServer(list, ID_A), { id: ID_A, project: 'alpha', conn: { ...conn, token: 'new' } });
    expect(isCurrent(started, readded, ID_A, started + 2)).toBe(false);
  });
  it('keeps a poll for an id-less entry by its host:port key, and drops it once removed', () => {
    const withLegacy: Server[] = [...list, { id: null, project: null, conn: { ...conn, host: '10.0.0.4' } }];
    expect(isCurrent(5, withLegacy, '10.0.0.4:7317', 5)).toBe(true);
    expect(isCurrent(5, removeServer(withLegacy, '10.0.0.4:7317'), '10.0.0.4:7317', 6)).toBe(false);
  });
  it('discards a poll for a server that was never listed', () => {
    expect(isCurrent(5, list, 'cccccccccccccccc', 5)).toBe(false);
  });
});

describe('needsConfig', () => {
  it('reads a server once a launch, even one too old to send its id', () => {
    expect(needsConfig('10.0.0.2:7317', new Set(), new Set())).toBe(true);
    // Read already: an id-less server never gains an id, so it must not be read every tick.
    expect(needsConfig('10.0.0.2:7317', new Set(['10.0.0.2:7317']), new Set())).toBe(false);
  });
  it('a failed read waits for the server to answer again', () => {
    expect(needsConfig(ID_A, new Set(), new Set([ID_A]))).toBe(false);
  });
});

describe('one answer that is missing', () => {
  const ok = summarize(undefined, { ok: true, pending: 2, first: 'x' }, 1000);
  const missed: PollResult = { ok: false, kind: 'unreachable' };

  it('does not make a repo unreachable; a second in a row does', () => {
    const once = summarize(ok, missed, 6000);
    expect(once).toMatchObject({ status: 'ok', pending: 2, seenAt: 1000 });
    expect(summarize(once, missed, 11_000)).toMatchObject({ status: 'offline', pending: 2, seenAt: 1000 });
    const back = summarize(once, { ok: true, pending: 2, first: 'x' }, 11_000);
    expect(summarize(back, missed, 16_000).status).toBe('ok');
  });

  it('counts at once for one that was not in reach', () => {
    expect(summarize(undefined, missed, 1).status).toBe('offline');
    expect(summarize(summarize(undefined, missed, 1), missed, 2).status).toBe('offline');
  });
});
