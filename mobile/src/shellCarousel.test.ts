import { keepCurrent, nextIndex } from './shellCarousel';

const ids = ['a', 'b', 'c'];

describe('nextIndex', () => {
  it('steps forward and back', () => {
    expect(nextIndex(ids, 'a', 1)).toBe('b');
    expect(nextIndex(ids, 'c', -1)).toBe('b');
  });

  it('stays on the last going forward (the "+" page is the screen\'s)', () => {
    expect(nextIndex(ids, 'c', 1)).toBe('c');
  });

  it('stays on the first going back', () => {
    expect(nextIndex(ids, 'a', -1)).toBe('a');
  });

  it('starts at the first when nothing is current or the current one is gone', () => {
    expect(nextIndex(ids, null, 1)).toBe('a');
    expect(nextIndex(ids, 'zz', -1)).toBe('a');
  });

  it('is null with no sessions', () => {
    expect(nextIndex([], 'a', 1)).toBeNull();
  });
});

describe('keepCurrent', () => {
  it('keeps the current one while it is listed', () => {
    expect(keepCurrent(ids, 'b')).toBe('b');
  });

  it('picks the first after the current one closes', () => {
    expect(keepCurrent(['a', 'c'], 'b')).toBe('a');
    expect(keepCurrent(ids, null)).toBe('a');
  });

  it('is null with no sessions', () => {
    expect(keepCurrent([], 'b')).toBeNull();
  });
});
