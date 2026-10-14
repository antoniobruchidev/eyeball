import { fitFontSize, fontOnSize, fontOnWidth, MAX_FONT, MIN_FONT, pinchFontSize } from './pinch';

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

describe('fontOnSize', () => {
  it('fits an 80-column frame to the width (xterm default size is not special)', () => {
    expect(fontOnSize({ cols: 80, lastCols: null, viewportWidth: 390, current: 10, pinched: false })).toBe(8);
  });
  it('keeps a pinched font for a repeated size, refits when the columns change', () => {
    expect(fontOnSize({ cols: 80, lastCols: 80, viewportWidth: 390, current: 14, pinched: true })).toBe(14);
    expect(fontOnSize({ cols: 120, lastCols: 80, viewportWidth: 390, current: 14, pinched: true })).toBe(5);
  });
});

describe('fontOnWidth', () => {
  it('refits when the width changes', () => {
    expect(fontOnWidth({ cols: 80, viewportWidth: 800, current: 8, pinched: false })).toBe(16);
  });
  it('does nothing before a size is known, and preserves a user pinch', () => {
    expect(fontOnWidth({ cols: null, viewportWidth: 800, current: 10, pinched: false })).toBe(10);
    expect(fontOnWidth({ cols: 80, viewportWidth: 800, current: 14, pinched: true })).toBe(14);
  });
});
