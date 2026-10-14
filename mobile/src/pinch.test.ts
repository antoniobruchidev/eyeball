import { fitFontSize, MAX_FONT, MIN_FONT, pinchFontSize } from './pinch';

describe('fitFontSize', () => {
  it('fits the columns to the viewport width', () => {
    // xterm's monospace cell is ~0.6em wide: 390px / (120 cols * 0.6) ≈ 5.4
    expect(fitFontSize(390, 120)).toBe(Math.max(MIN_FONT, 5));
    expect(fitFontSize(390, 40)).toBe(16);
  });
  it('stays within the bounds', () => {
    expect(fitFontSize(100, 500)).toBe(MIN_FONT);
    expect(fitFontSize(5000, 10)).toBe(MAX_FONT);
  });
});

describe('pinchFontSize', () => {
  it('scales with the finger distance', () => {
    expect(pinchFontSize(8, 100, 200)).toBe(16);
    expect(pinchFontSize(8, 100, 50)).toBe(MIN_FONT);
  });
  it('ignores a degenerate start', () => {
    expect(pinchFontSize(8, 0, 120)).toBe(8);
  });
});
