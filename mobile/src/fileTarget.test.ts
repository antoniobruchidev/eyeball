import { getInboxItem, listInbox } from './api';
import { resolveTarget } from './fileTarget';
import type { Connection } from './types';

jest.mock('./api', () => ({ getInboxItem: jest.fn(), listInbox: jest.fn() }));

const conn = {} as Connection;
const base = { session_id: null, created_at: '2026-10-20T00:00:00Z', first_line: '', message: null, checkout: null, reason: null, is_dir: false };
const entry = (over: object) => ({ id: '1', kind: 'file', path: 'a.py', ...base, ...over });

beforeEach(() => jest.resetAllMocks());

describe('resolveTarget', () => {
  it('rejects an item that is not a file', async () => {
    (getInboxItem as jest.Mock).mockResolvedValue(entry({ kind: 'reply', path: null }));
    await expect(resolveTarget(conn, { item: '1' })).rejects.toThrow('not a file');
  });

  it('resolves an item with its checkout, reason and directory flag', async () => {
    (getInboxItem as jest.Mock).mockResolvedValue(entry({ checkout: '/w', reason: 'look', is_dir: true, path: 'src' }));
    expect(await resolveTarget(conn, { item: '1' })).toEqual({
      path: 'src', checkout: '/w', reason: 'look', sentAt: base.created_at, isDir: true,
    });
  });

  it('fails when latest finds no file', async () => {
    (listInbox as jest.Mock).mockResolvedValue([]);
    await expect(resolveTarget(conn, { latest: '1' })).rejects.toThrow('has not sent a file');
  });

  it('skips replies and permissions to the newest file', async () => {
    (listInbox as jest.Mock).mockResolvedValue([
      entry({ id: '3', kind: 'reply', path: null }),
      entry({ id: '2', kind: 'permission', path: null }),
      entry({ id: '1', path: 'b.md' }),
    ]);
    expect((await resolveTarget(conn, { latest: '1' })).path).toBe('b.md');
  });

  it('flags a latest that is a directory', async () => {
    (listInbox as jest.Mock).mockResolvedValue([entry({ path: 'docs', is_dir: true })]);
    expect((await resolveTarget(conn, { latest: '1' })).isDir).toBe(true);
  });

  it('opens a plain path with its checkout', async () => {
    expect(await resolveTarget(conn, { path: 'x/y.ts', checkout: '/w' })).toEqual({
      path: 'x/y.ts', checkout: '/w', reason: null, sentAt: null, isDir: false,
    });
    await expect(resolveTarget(conn, {})).rejects.toThrow('no file given');
  });
});
