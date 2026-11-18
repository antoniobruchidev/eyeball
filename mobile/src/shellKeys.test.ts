import { ctrlOf, keySequence, swallowBack } from './shellKeys';
import { injectCall } from './shellBridge';

describe('keySequence', () => {
  it('maps esc and tab', () => {
    expect(keySequence('esc', false)).toBe('\x1b');
    expect(keySequence('tab', false)).toBe('\t');
  });
  it('maps arrows in normal mode', () => {
    expect(keySequence('up', false)).toBe('\x1b[A');
    expect(keySequence('down', false)).toBe('\x1b[B');
    expect(keySequence('right', false)).toBe('\x1b[C');
    expect(keySequence('left', false)).toBe('\x1b[D');
  });
  it('maps arrows in application cursor mode', () => {
    expect(keySequence('up', true)).toBe('\x1bOA');
    expect(keySequence('down', true)).toBe('\x1bOB');
    expect(keySequence('right', true)).toBe('\x1bOC');
    expect(keySequence('left', true)).toBe('\x1bOD');
  });
});

describe('ctrlOf', () => {
  it('converts single ASCII characters', () => {
    expect(ctrlOf('c')).toBe('\x03');
    expect(ctrlOf('C')).toBe('\x03');
    expect(ctrlOf('[')).toBe('\x1b');
    expect(ctrlOf(' ')).toBe('\x00');
    expect(ctrlOf('?')).toBe('\x7f');
  });
  it('leaves other input alone', () => {
    expect(ctrlOf('ab')).toBe('ab');
    expect(ctrlOf('é')).toBe('é');
    // 'ß'.toUpperCase() is 'SS': it must not become Ctrl-S (XOFF).
    expect(ctrlOf('ß')).toBe('ß');
    expect(ctrlOf('ı')).toBe('ı');
  });
});

describe('swallowBack', () => {
  it('is true within 400 ms of an escape', () => {
    expect(swallowBack(1000, 1300)).toBe(true);
    expect(swallowBack(1000, 1500)).toBe(false);
    expect(swallowBack(null, 5)).toBe(false);
  });
});

describe('injectCall', () => {
  it('wraps a message for the page', () => {
    expect(injectCall({ t: 'focus' })).toBe('window.__eyeball({"t":"focus"});true;');
  });
});
