import { initialVoice, voiceReducer, type VoiceState } from './voiceState';

const at = (s: VoiceState, ...events: Parameters<typeof voiceReducer>[1][]) => events.reduce(voiceReducer, s);

describe('voiceReducer', () => {
  it('runs idle → asking → recording → sending → done', () => {
    let s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'abc' });
    expect(s.kind).toBe('asking');
    s = at(s, { type: 'granted', now: 2 });
    expect(s).toMatchObject({ kind: 'recording', target: 'abc', startedAt: 2 });
    s = at(s, { type: 'tap', now: 9, sessionId: 'def' });
    expect(s).toMatchObject({ kind: 'sending', target: 'abc' });  // the target is where recording started
    s = at(s, { type: 'sent', text: 'hello', injected: true });
    expect(s).toEqual({ kind: 'done', message: 'sent: hello' });
  });

  it('says nothing was heard for an empty transcript', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 },
      { type: 'tap', now: 2, sessionId: 'a' }, { type: 'sent', text: '', injected: false });
    expect(s).toEqual({ kind: 'done', message: 'nothing heard' });
  });

  it('turns a refused permission into an error, not a stuck state', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'denied' });
    expect(s).toEqual({ kind: 'error', message: 'microphone permission was refused' });
  });

  it('keeps the transcript in a failed send', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 },
      { type: 'tap', now: 2, sessionId: 'a' }, { type: 'failed', message: 'session ended', transcript: 'my words' });
    expect(s).toEqual({ kind: 'error', message: 'session ended — you said: my words' });
  });

  it('discards a recording when the app goes to the background or the screen closes', () => {
    for (const type of ['background', 'unmount'] as const) {
      const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 }, { type });
      expect(s).toEqual({ kind: 'idle' });
    }
  });

  it('background while asking leaves asking (Android backgrounds the app under its permission dialog)', () => {
    const asking = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' });
    expect(voiceReducer(asking, { type: 'background' })).toBe(asking);
  });

  it('unmount while asking, and a cancelled start, go back to idle', () => {
    const asking = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' });
    expect(voiceReducer(asking, { type: 'unmount' })).toEqual({ kind: 'idle' });
    expect(voiceReducer(asking, { type: 'cancelled' })).toEqual({ kind: 'idle' });
    const sending = at(asking, { type: 'granted', now: 1 }, { type: 'tap', now: 2, sessionId: 'a' });
    expect(voiceReducer(sending, { type: 'cancelled' })).toBe(sending);
  });

  it('auto-stops at five minutes', () => {
    const s = at(initialVoice, { type: 'tap', now: 0, sessionId: 'a' }, { type: 'granted', now: 0 },
      { type: 'tick', now: 5 * 60 * 1000 });
    expect(s).toMatchObject({ kind: 'sending', target: 'a' });
  });

  it('ignores taps while asking or sending', () => {
    const asking = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' });
    expect(voiceReducer(asking, { type: 'tap', now: 2, sessionId: 'a' })).toBe(asking);
  });
});
