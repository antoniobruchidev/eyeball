import { unlockErrorText, voiceCardLabel } from './unlockText';

describe('voiceCardLabel', () => {
  it('asks for an unlock while locked', () => {
    expect(voiceCardLabel(true)).toBe('Unlock to talk');
  });
  it('invites a recording when unlocked', () => {
    expect(voiceCardLabel(false)).toBe('Tap to record a message');
  });
});

describe('unlockErrorText', () => {
  it('says 1 try left in the singular', () => {
    expect(unlockErrorText({ kind: 'wrong', remaining: 1 })).toBe('Wrong password. 1 try left.');
  });

  it('counts the tries left', () => {
    expect(unlockErrorText({ kind: 'wrong', remaining: 3 })).toBe('Wrong password. 3 tries left.');
    expect(unlockErrorText({ kind: 'wrong', remaining: null })).toBe('Wrong password.');
  });
  it('words every other refusal', () => {
    expect(unlockErrorText({ kind: 'locked_out' })).toBe(
      'This phone is locked out of the terminal. Clear it from another unlocked device or on the computer.');
    expect(unlockErrorText({ kind: 'too_many' })).toBe('Too many wrong passwords. Try again later.');
    expect(unlockErrorText({ kind: 'no_password' })).toBe(
      'Set a terminal password on the computer with `eyeball terminal-password` to use the terminal remotely.');
    expect(unlockErrorText({ kind: 'no_screen_lock' })).toBe('Set a screen lock on this phone to unlock the terminal.');
    expect(unlockErrorText({ kind: 'biometric_failed' })).toBe('Unlock cancelled.');
    expect(unlockErrorText({ kind: 'error', message: 'boom' })).toBe('boom');
  });
  it('has no text for the outcomes that are not errors', () => {
    expect(unlockErrorText({ kind: 'ok' })).toBeNull();
    expect(unlockErrorText({ kind: 'need_password' })).toBeNull();
  });
});
