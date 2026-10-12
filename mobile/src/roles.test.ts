import { nextAfter } from './review';
import { byTier, hasPaid, pickerRoles, pickKey, resolvePick, resolveTier, visible } from './roles';
import type { Task } from './types';

const t = (id: number, role: string | null | undefined): Task => ({
  id, title: 't', path: '/', what_to_check: 'w', status: 'pending',
  feature: null, priority: 'normal', role,
});

const tasks = [t(1, 'admin'), t(2, 'guest'), t(3, null), t(4, 'old')];

describe('pickerRoles', () => {
  it('lists declared roles, then undeclared ones still on tasks', () => {
    expect(pickerRoles(['guest', 'admin'], tasks)).toEqual([
      { name: 'guest', undeclared: false },
      { name: 'admin', undeclared: false },
      { name: 'old', undeclared: true },
    ]);
  });
});

describe('visible', () => {
  it('shows everything for All and a role plus role-less tasks otherwise', () => {
    expect(visible(tasks, null)).toHaveLength(4);
    expect(visible(tasks, 'admin').map((x) => x.id)).toEqual([1, 3]);
    expect(visible([t(9, undefined)], 'admin')).toHaveLength(1);
  });
});

it('falls back to All for a pick no longer offered', () => {
  const roles = pickerRoles(['guest'], []);
  expect(resolvePick('guest', roles)).toBe('guest');
  expect(resolvePick('admin', roles)).toBeNull();
});

it('advances within the picked role after a verdict', () => {
  const view = visible(tasks, 'admin');
  expect(nextAfter(view, 1)).toBe(3);
});

describe('pickKey', () => {
  it('is stable per server and safe for SecureStore', () => {
    const a = pickKey({ host: '10.0.0.2', port: 7317, token: 'x' });
    expect(a).toBe(pickKey({ host: '10.0.0.2', port: 7317, token: 'other' }));
    expect(a).not.toBe(pickKey({ host: '10.0.0.3', port: 7317, token: 'x' }));
    expect(a).toMatch(/^eyeball\.rolePick\.[0-9a-f]+$/);
  });
});

describe('tier', () => {
  const mixed = [{ ...t(1, 'admin'), paid: true }, t(2, 'admin'), { ...t(3, null), paid: true }];
  it('splits free and paid, with a missing flag counted as free', () => {
    expect(byTier(mixed, 'free').map((x) => x.id)).toEqual([2]);
    expect(byTier(mixed, 'paid').map((x) => x.id)).toEqual([1, 3]);
    expect(byTier(mixed, null)).toHaveLength(3);
  });
  it('combines with a role pick', () => {
    expect(byTier(visible(mixed, 'admin'), 'paid').map((x) => x.id)).toEqual([1, 3]);
  });
  it('drops a saved tier when nothing is paid', () => {
    expect(hasPaid([t(1, null)])).toBe(false);
    expect(resolveTier('paid', [t(1, null)])).toBeNull();
    expect(resolveTier('paid', mixed)).toBe('paid');
  });
});
