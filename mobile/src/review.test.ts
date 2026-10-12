import { findTask, headerLine, nextAfter, notePayload, verdictButtons } from './review';
import type { TaskList } from './api';

const task = (id: number) => ({
  id,
  title: `t${id}`,
  path: '/',
  what_to_check: 'w',
  status: 'pending' as const,
  feature: null,
  priority: 'normal' as const,
});

const list = (ids: number[], failed = 0): TaskList => ({
  tasks: ids.map(task),
  counts: { pending: ids.length, screened: 0, passed: 9, failed, archived: 3 },
});

describe('headerLine', () => {
  it('counts what is listed', () => {
    expect(headerLine(list([1, 2]))).toBe('2 awaiting review');
  });
  it('appends failed only when there are some', () => {
    expect(headerLine(list([1], 3))).toBe('1 awaiting review · 3 failed');
    expect(headerLine(list([], 0))).toBe('0 awaiting review');
  });
});

describe('findTask', () => {
  it('finds a listed task and misses one that left the queue', () => {
    expect(findTask(list([1, 2]), 2)?.id).toBe(2);
    expect(findTask(list([1]), 2)).toBeUndefined();
  });
});

describe('verdictButtons', () => {
  it('fail needs a note with real text; pass never does', () => {
    expect(verdictButtons({ note: '', busy: false })).toEqual({ pass: true, fail: false });
    expect(verdictButtons({ note: ' \n ', busy: false })).toEqual({ pass: true, fail: false });
    expect(verdictButtons({ note: 'broken', busy: false })).toEqual({ pass: true, fail: true });
  });
  it('disables both while a verdict is in flight', () => {
    expect(verdictButtons({ note: 'broken', busy: true })).toEqual({ pass: false, fail: false });
  });
});

describe('notePayload', () => {
  it('sends a trimmed note, or null when blank', () => {
    expect(notePayload('  looks good \n')).toBe('looks good');
    expect(notePayload('   ')).toBeNull();
  });
});

describe('nextAfter', () => {
  const t = (id: number) => ({ id, title: '', path: '', what_to_check: '', status: 'pending', feature: null, priority: 'normal' }) as const;
  const tasks = [t(1), t(2), t(3)];

  it('moves to the task after the one just reviewed', () => {
    expect(nextAfter(tasks, 1)).toBe(2);
    expect(nextAfter(tasks, 2)).toBe(3);
  });

  it('falls back to the one before when the last is reviewed', () => {
    expect(nextAfter(tasks, 3)).toBe(2);
  });

  it('never returns the task just reviewed', () => {
    expect(nextAfter([t(7)], 7)).toBeNull();
  });

  it('is null for an empty queue', () => {
    expect(nextAfter([], 1)).toBeNull();
  });

  it('starts from the top when the reviewed task is already gone', () => {
    expect(nextAfter(tasks, 99)).toBe(1);
  });
});
