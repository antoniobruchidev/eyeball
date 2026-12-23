import type { UnlockResult } from './terminalLock';

/** The voice card's status line: a lock invites an unlock, otherwise a recording. */
export function voiceCardLabel(locked: boolean): string {
  return locked ? 'Unlock to talk' : 'Tap to record a message';
}

/** What to tell the owner about an unlock that did not finish; null for the outcomes that are not errors. */
export function unlockErrorText(result: UnlockResult): string | null {
  switch (result.kind) {
    case 'ok':
    case 'need_password':
      return null;
    case 'wrong':
      return result.remaining === null ? 'Wrong password.' : `Wrong password. ${result.remaining} ${result.remaining === 1 ? 'try' : 'tries'} left.`;
    case 'locked_out':
      return 'This phone is locked out of the terminal. Clear it from another unlocked device or on the computer.';
    case 'too_many':
      return 'Too many wrong passwords. Try again later.';
    case 'no_password':
      return 'Set a terminal password on the computer with `eyeball terminal-password` to use the terminal remotely.';
    case 'no_screen_lock':
      return 'Set a screen lock on this phone to unlock the terminal.';
    case 'biometric_failed':
      return 'Unlock cancelled.';
    case 'error':
      return result.message;
  }
}
