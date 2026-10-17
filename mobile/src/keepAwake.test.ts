import { staysAwake } from './keepAwake';

describe('staysAwake', () => {
  it('holds the screen while a reply is read or waits on a code block or table', () => {
    expect(staysAwake('speaking', 'idle')).toBe(true);
    expect(staysAwake('waiting', 'idle')).toBe(true);
  });

  it('holds the screen while a message is recorded or sent', () => {
    for (const kind of ['asking', 'recording', 'stopping', 'sending'] as const) {
      expect(staysAwake('idle', kind)).toBe(true);
    }
  });

  it('lets the phone sleep when nothing is playing, paused, or a take waits for review', () => {
    expect(staysAwake('idle', 'idle')).toBe(false);
    expect(staysAwake('ready', 'review')).toBe(false);
    expect(staysAwake('idle', 'done')).toBe(false);
  });
});
