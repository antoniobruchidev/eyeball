import { decodeBase64, encodeBase64 } from './base64';

describe('base64', () => {
  it('round-trips every byte value', () => {
    const all = new Uint8Array(256).map((_, i) => i);
    expect(Array.from(decodeBase64(encodeBase64(all)))).toEqual(Array.from(all));
  });
  it('matches the standard alphabet and padding', () => {
    expect(encodeBase64(new TextEncoder().encode('Man'))).toBe('TWFu');
    expect(encodeBase64(new TextEncoder().encode('Ma'))).toBe('TWE=');
    expect(encodeBase64(new TextEncoder().encode('M'))).toBe('TQ==');
    expect(encodeBase64(new Uint8Array(0))).toBe('');
  });
});
