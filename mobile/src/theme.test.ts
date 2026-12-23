import { schemes } from './theme';

const light = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

describe.each(Object.entries(schemes))('%s', (_name, c) => {
  it.each(['pass', 'fail'] as const)('white can be read on %s', (bg) => {
    expect(contrast(c.onAccent, c[bg])).toBeGreaterThanOrEqual(4.5);
  });
  it.each(['text', 'muted', 'error'] as const)('%s can be read on a page and a card', (fg) => {
    expect(contrast(c[fg], c.page)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(c[fg], c.card)).toBeGreaterThanOrEqual(4.5);
  });
  it.each(['pass', 'fail', 'wait', 'muted'] as const)('a dot in %s stands out', (dot) => {
    expect(contrast(c[dot], c.page)).toBeGreaterThanOrEqual(3);
  });
});
