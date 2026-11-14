import type { Device } from './api';
import { relativeTime, rotate, rotateConfirm, waitingCount, waitingLine } from './devices';
import { saveToken, type Server } from './servers';

jest.mock('./api', () => ({ rotateToken: jest.fn() }));
// eslint-disable-next-line @typescript-eslint/no-require-imports
const api = require('./api') as { rotateToken: jest.Mock };

const dev = (state: Device['state']): Device => ({
  id: state, name: 'n', kind: 'owner', state, user_agent: '', first_ip: '', last_ip: '', created_at: '', last_seen: '',
});
const conn = { host: '10.0.0.2', port: 7317, token: 'old', secure: false, device: 'secret' };

describe('waitingCount', () => {
  it('counts only the pending ones', () => {
    expect(waitingCount([dev('pending'), dev('allowed'), dev('denied'), dev('pending')])).toBe(2);
    expect(waitingCount([])).toBe(0);
  });
  it('words the banner', () => {
    expect(waitingLine(1)).toBe('1 device waiting');
    expect(waitingLine(3)).toBe('3 devices waiting');
  });
});

describe('relativeTime', () => {
  const now = Date.parse('2026-10-17T12:00:00Z');
  it('speaks in minutes, hours and days', () => {
    expect(relativeTime('2026-10-17T11:59:50Z', now)).toBe('just now');
    expect(relativeTime('2026-10-17T11:55:00Z', now)).toBe('5 minutes ago');
    expect(relativeTime('2026-10-17T09:00:00Z', now)).toBe('3 hours ago');
    expect(relativeTime('2026-10-15T12:00:00Z', now)).toBe('2 days ago');
    expect(relativeTime('', now)).toBe('never');
  });
});

describe('rotate', () => {
  beforeEach(() => api.rotateToken.mockReset());

  it('saves the new owner token and leaves the device alone', async () => {
    api.rotateToken.mockResolvedValue({ kind: 'owner', token: 'fresh' });
    const list: Server[] = [{ id: 'a', project: 'p', conn }];
    let saved: Server[] | null = null;
    await rotate(conn, 'owner', (token) => { saved = saveToken(list, conn, token); });
    expect(api.rotateToken).toHaveBeenCalledWith(conn, 'owner', undefined);
    expect(saved![0].conn).toEqual({ ...conn, token: 'fresh' });
    expect(saved![0].conn.device).toBe('secret');
  });

  it.each(['tester', 'probe'] as const)('changes nothing locally for the %s token', async (kind) => {
    api.rotateToken.mockResolvedValue({ kind, token: 'x' });
    const save = jest.fn();
    await rotate(conn, kind, save);
    expect(save).not.toHaveBeenCalled();
  });

  it('saves nothing when the rotation fails', async () => {
    api.rotateToken.mockRejectedValue(new Error('boom'));
    const save = jest.fn();
    await expect(rotate(conn, 'owner', save)).rejects.toThrow('boom');
    expect(save).not.toHaveBeenCalled();
  });

  it('words the confirm for each kind', () => {
    expect(rotateConfirm('tester')).toBe('Rotate the tester token? Everyone using it is signed out and its devices are forgotten.');
    expect(rotateConfirm('owner')).toContain('This phone stays signed in.');
  });
});
