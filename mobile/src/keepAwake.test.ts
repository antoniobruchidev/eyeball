import { AWAKE_AFTER_OUTPUT_MS, staysAwake } from './keepAwake';

describe('staysAwake', () => {
  it('holds the screen while Claude is still writing to the terminal', () => {
    expect(staysAwake({ now: 10_000, lastOutputAt: 10_000 - AWAKE_AFTER_OUTPUT_MS + 1, speaking: false })).toBe(true);
  });

  it('lets the screen sleep once the terminal has gone quiet', () => {
    expect(staysAwake({ now: 100_000, lastOutputAt: 100_000 - AWAKE_AFTER_OUTPUT_MS, speaking: false })).toBe(false);
  });

  it('lets the screen sleep before any output arrived', () => {
    expect(staysAwake({ now: 5, lastOutputAt: null, speaking: false })).toBe(false);
  });

  it('holds the screen while a reply is read aloud, however long the terminal was quiet', () => {
    expect(staysAwake({ now: 100_000, lastOutputAt: null, speaking: true })).toBe(true);
  });
});
