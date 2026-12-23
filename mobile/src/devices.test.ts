import type { Device } from './api';
import { answerAt, asking, askText, ofComputer, ofRepo, relativeTime } from './devices';

const dev = (state: Device['state']): Device => ({
  id: state, name: 'n', kind: 'owner', state, user_agent: '', first_ip: '', last_ip: '', created_at: '', last_seen: '',
});

describe('who asks', () => {
  const list = [dev('pending'), dev('allowed'), dev('denied'), { ...dev('allowed'), id: 'out', locked_out: true }, { ...dev('pending'), id: 't', kind: 'tester' as const }];
  it('devices to let in, and those locked out of the terminal', () => {
    expect(asking(list).map((d) => d.id)).toEqual(['pending', 'out', 't']);
  });
  it('the owner\'s devices belong to the computer, the others to the repo', () => {
    expect(ofRepo(asking(list), true).map((d) => d.id)).toEqual(['t']);
    expect(ofRepo(asking(list), false)).toHaveLength(3);
    expect(ofComputer([asking(list), asking(list)]).map((d) => d.id)).toEqual(['pending', 'out']);
  });
  it('says who, as what and since when', () => {
    const now = Date.parse('2026-10-17T12:00:00Z');
    const d = { ...dev('pending'), name: 'Pixel 8', created_at: '2026-10-17T11:55:00Z' };
    expect(askText(d, now)).toEqual({ title: 'Pixel 8 asks to be let in', detail: 'As your own device, 5 minutes ago' });
    expect(askText({ ...d, kind: 'tester' }, now).detail).toBe('As a tester, 5 minutes ago');
    expect(askText({ ...d, kind: 'probe' }, now).detail).toBe('As a probe, 5 minutes ago');
    expect(askText({ ...d, state: 'allowed', locked_out: true }, now)).toEqual({
      title: 'Pixel 8 is locked out of the terminal', detail: 'Too many wrong passwords. Your own device',
    });
  });
});

describe('answerAt', () => {
  const manager = { host: 'my-box.example.ts.net', port: 7307, token: 'secret-token', secure: true, device: 'secret-device' };
  const repo = { ...manager, port: 7317 };
  it('an owner device at the manager, a tester or probe at the dashboard of the repo', () => {
    expect(answerAt('owner', repo, manager)).toEqual({ url: 'https://my-box.example.ts.net:7307/', where: 'the repo manager' });
    for (const kind of ['tester', 'probe'] as const) {
      expect(answerAt(kind, repo, manager)).toEqual({ url: 'https://my-box.example.ts.net:7317/', where: 'the repo’s dashboard' });
    }
    expect(answerAt('owner', repo, null).url).toBe('https://my-box.example.ts.net:7317/');
  });
  it('carries no secret', () => {
    expect(JSON.stringify([answerAt('owner', repo, manager), answerAt('tester', repo, manager)])).not.toContain('secret');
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
