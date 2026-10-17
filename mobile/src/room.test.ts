import { canDelete, clampDuration, linkify, merge, MAX_NOTE_MS, roomView, senderLabel, syncRoom } from './room';
import type { RoomMessage, RoomPage } from './types';

function msg(id: number, over: Partial<RoomMessage> = {}): RoomMessage {
  return {
    id, created_at: '2026-10-17T10:00:00Z', sender: { id: 'x', name: 'Ana', kind: 'tester' }, mine: false,
    body: `m${id}`, audio: false, duration_ms: null, secret: false, deleted: false, ...over,
  };
}

describe('merge', () => {
  it('dedupes by id (the newer copy wins) and orders ascending', () => {
    const out = merge([msg(2), msg(1)], [msg(3), msg(2, { deleted: true, body: null })]);
    expect(out.map((m) => m.id)).toEqual([1, 2, 3]);
    expect(out[1].deleted).toBe(true);
  });
  it('drops everything at or below cleared_through', () => {
    expect(merge([msg(1), msg(2), msg(5)], [msg(6)], 5).map((m) => m.id)).toEqual([6]);
  });
});

describe('canDelete', () => {
  it('the owner deletes anything; anyone else only their own', () => {
    expect(canDelete(msg(1), 'owner')).toBe(true);
    expect(canDelete(msg(1), 'tester')).toBe(false);
    expect(canDelete(msg(1), 'probe')).toBe(false);
    expect(canDelete(msg(1, { mine: true }), 'tester')).toBe(true);
  });
});

describe('senderLabel', () => {
  it('says You, Owner (to a tester) or the name', () => {
    expect(senderLabel(msg(1, { mine: true }), 'tester')).toBe('You');
    expect(senderLabel(msg(1, { sender: { id: 'o', name: 'Antonio', kind: 'owner' } }), 'tester')).toBe('Owner');
    expect(senderLabel(msg(1, { sender: { id: 'o', name: 'Antonio', kind: 'owner' } }), 'owner')).toBe('Antonio');
    expect(senderLabel(msg(1), 'tester')).toBe('Ana');
  });
});

describe('linkify', () => {
  it('links http(s) and leaves trailing punctuation outside', () => {
    expect(linkify('see https://a.io/x, ok')).toEqual([
      { text: 'see ' }, { text: 'https://a.io/x', href: 'https://a.io/x' }, { text: ', ok' },
    ]);
  });
  it('leaves other schemes as plain text', () => {
    expect(linkify('javascript:alert(1) data:text/html,x')).toEqual([{ text: 'javascript:alert(1) data:text/html,x' }]);
  });
});

describe('clampDuration', () => {
  it('never exceeds the server limit nor goes below 1 ms', () => {
    expect(clampDuration(200_000)).toBe(MAX_NOTE_MS);
    expect(clampDuration(0)).toBe(1);
    expect(clampDuration(4321.7)).toBe(4322);
  });
});

describe('syncRoom', () => {
  const page = (messages: RoomMessage[], cleared = 0): RoomPage => ({ messages, unread: 0, cleared_through: cleared });
  it('pages forward when a burst left a gap after the cache', async () => {
    const calls: number[] = [];
    const out = await syncRoom([msg(1)], async (after) => {
      calls.push(after);
      return after === 0 ? page([msg(5), msg(6)]) : page([msg(2), msg(3), msg(4)]);
    });
    expect(calls).toEqual([0, 1]);
    expect(out.map((m) => m.id)).toEqual([1, 2, 3, 4, 5, 6]);
  });
  it('applies a clear', async () => {
    const out = await syncRoom([msg(1), msg(2)], async () => page([msg(3)], 2));
    expect(out.map((m) => m.id)).toEqual([3]);
  });
});

describe('roomView', () => {
  it('is the owner only for a server whose config said owner', () => {
    expect(roomView({ a: 'owner' }, 'a')).toEqual({ owner: true, role: 'owner' });
    expect(roomView({ a: 'tester' }, 'a')).toEqual({ owner: false, role: 'tester' });
    expect(roomView({ a: 'probe' }, 'a')).toEqual({ owner: false, role: 'probe' });
  });

  it('treats a role not read yet, or a server not identified, as not the owner', () => {
    expect(roomView({ a: 'owner' }, 'b')).toEqual({ owner: false, role: 'tester' });
    expect(roomView({}, null)).toEqual({ owner: false, role: 'tester' });
  });
});
