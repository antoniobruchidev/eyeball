import { isPhone, isSplit } from './layout';

describe('isSplit', () => {
  it('splits from 768 up', () => {
    expect(isSplit(767)).toBe(false);
    expect(isSplit(768)).toBe(true);
    expect(isSplit(1366)).toBe(true);
  });
});

describe('isPhone', () => {
  it('judges by the short side, so rotation does not change the answer', () => {
    expect(isPhone(390, 844)).toBe(true);
    expect(isPhone(844, 390)).toBe(true);
    expect(isPhone(820, 1180)).toBe(false);
    expect(isPhone(1180, 820)).toBe(false);
    expect(isPhone(600, 960)).toBe(false);
  });
});
