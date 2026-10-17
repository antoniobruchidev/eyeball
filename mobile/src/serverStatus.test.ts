import { ApiError } from './api';
import { roomTotal, withRoom, inboxTotal, isCurrent, needsConfig, pollFailure, summarize, withInbox } from './serverStatus';
import { removeServer, upsertServer, type Server } from './servers';

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const ID_A = 'aaaaaaaaaaaaaaaa';
const ID_B = 'bbbbbbbbbbbbbbbb';
const list: Server[] = [
  { id: ID_A, project: 'alpha', conn },
  { id: ID_B, project: 'beta', conn: { ...conn, host: '10.0.0.3' } },
];

describe('summarize', () => {
  it('a pending device is waiting, without a badge', () => {
    const prev = { status: 'ok' as const, pending: 4, inbox: 2, room: 0 };
    expect(summarize(prev, { ok: false, kind: 'pending' })).toEqual({ status: 'waiting', pending: 0, inbox: 2, room: 0 });
  });
  it('a denied device is denied, without a badge', () => {
    expect(summarize(undefined, { ok: false, kind: 'denied' })).toEqual({ status: 'denied', pending: 0, inbox: 0, room: 0 });
  });
  it('pollFailure tells pending and denied apart', () => {
    expect(pollFailure(new ApiError('pending', 'x'))).toEqual({ ok: false, kind: 'pending' });
    expect(pollFailure(new ApiError('denied', 'x'))).toEqual({ ok: false, kind: 'denied' });
  });
  it('a successful poll is ok with its count', () => {
    expect(summarize(undefined, { ok: true, pending: 3 })).toEqual({ status: 'ok', pending: 3, inbox: 0, room: 0 });
  });
  it('a 401 is rejected, without a badge', () => {
    const prev = { status: 'ok' as const, pending: 4, inbox: 0, room: 0 };
    expect(summarize(prev, { ok: false, kind: 'unauthorized' })).toEqual({ status: 'rejected', pending: 0, inbox: 0, room: 0 });
  });
  it('a network error is offline with badge 0', () => {
    const prev = { status: 'ok' as const, pending: 4, inbox: 0, room: 0 };
    expect(summarize(prev, { ok: false, kind: 'unreachable' })).toEqual({ status: 'offline', pending: 0, inbox: 0, room: 0 });
  });
  it('a server error keeps what was known, or is offline when nothing was', () => {
    const prev = { status: 'ok' as const, pending: 4, inbox: 0, room: 0 };
    expect(summarize(prev, { ok: false, kind: 'other' })).toBe(prev);
    expect(summarize(undefined, { ok: false, kind: 'other' })).toEqual({ status: 'offline', pending: 0, inbox: 0, room: 0 });
  });
  it('keeps the inbox count across polls', () => {
    const prev = { status: 'offline' as const, pending: 0, inbox: 2, room: 0 };
    expect(summarize(prev, { ok: true, pending: 1 })).toEqual({ status: 'ok', pending: 1, inbox: 2, room: 0 });
  });
});

describe('room count', () => {
  it('is kept across polls and never mixed into the inbox', () => {
    const prev = { status: 'ok' as const, pending: 1, inbox: 2, room: 3 };
    expect(summarize(prev, { ok: true, pending: 5 })).toEqual({ status: 'ok', pending: 5, inbox: 2, room: 3 });
    expect(summarize(prev, { ok: false, kind: 'unreachable' })).toEqual({ status: 'offline', pending: 0, inbox: 2, room: 3 });
  });
  it('withRoom sets only the room count', () => {
    const prev = { status: 'ok' as const, pending: 1, inbox: 2, room: 0 };
    expect(withRoom(prev, 4)).toEqual({ status: 'ok', pending: 1, inbox: 2, room: 4 });
    expect(withRoom(undefined, 1)).toEqual({ status: 'ok', pending: 0, inbox: 0, room: 1 });
  });
  it('withInbox keeps the room count', () => {
    expect(withInbox({ status: 'ok', pending: 0, inbox: 0, room: 2 }, 5).room).toBe(2);
  });
  it('roomTotal counts the tabs that are up', () => {
    expect(roomTotal({
      a: { status: 'ok', pending: 0, inbox: 0, room: 2 },
      b: { status: 'offline', pending: 0, inbox: 0, room: 9 },
    })).toBe(2);
  });
});

describe('pollFailure', () => {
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

describe('withInbox', () => {
  it('sets the inbox count and leaves the status alone', () => {
    const prev = { status: 'offline' as const, pending: 0, inbox: 1, room: 0 };
    expect(withInbox(prev, 4)).toEqual({ status: 'offline', pending: 0, inbox: 4, room: 0 });
    expect(withInbox({ status: 'ok', pending: 2, inbox: 0, room: 0 }, 3)).toEqual({ status: 'ok', pending: 2, inbox: 3, room: 0 });
  });
  it('an inbox answer before any task poll means the server is up', () => {
    expect(withInbox(undefined, 2)).toEqual({ status: 'ok', pending: 0, inbox: 2, room: 0 });
  });
});

describe('inboxTotal', () => {
  it('adds the inboxes of the tabs that are up', () => {
    expect(inboxTotal({
      a: { status: 'ok', pending: 1, inbox: 2, room: 0 },
      b: { status: 'ok', pending: 0, inbox: 3, room: 0 },
      c: { status: 'offline', pending: 0, inbox: 7, room: 0 },
      d: { status: 'rejected', pending: 0, inbox: 1, room: 0 },
    })).toBe(5);
    expect(inboxTotal({})).toBe(0);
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
