import { findTask, headerLine, notePayload, verdictButtons } from './review';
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
