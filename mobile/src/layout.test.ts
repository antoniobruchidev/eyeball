import { isPhone, isSplit, isWide, LIST_WIDTH, paneWidth } from './layout';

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

describe('the list beside the page', () => {
  it('from 700 points', () => {
    expect(isWide(699)).toBe(false);
    expect(isWide(700)).toBe(true);
  });
  it('leaves the rest of the width to the page', () => {
    expect(paneWidth(390)).toBe(390);
    expect(paneWidth(1024)).toBe(1024 - LIST_WIDTH);
    // The checks have a third column only where that still fits.
    expect(isSplit(paneWidth(1024))).toBe(false);
    expect(isSplit(paneWidth(1366))).toBe(true);
  });
});
