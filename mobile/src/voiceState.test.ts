import { canRecord, initialVoice, MAX_RECORDING_MS, voiceReducer, type VoiceState } from './voiceState';

const at = (s: VoiceState, ...events: Parameters<typeof voiceReducer>[1][]) => events.reduce(voiceReducer, s);
const A = { server: 's1', session: 'abc' };
const B = { server: 's2', session: 'def' };
const recorded = (now = 1) => at(initialVoice, { type: 'record', now, target: A }, { type: 'granted', now });
const reviewing = () => at(recorded(1), { type: 'stop', now: 4001 }, { type: 'stopped', uri: 'file:///take.m4a' });

describe('voiceReducer', () => {
  it('runs idle → asking → recording → stopping → review → sending → done', () => {
    let s = at(initialVoice, { type: 'record', now: 1, target: A });
    expect(s).toEqual({ kind: 'asking', target: A });
    s = at(s, { type: 'granted', now: 2 });
    expect(s).toMatchObject({ kind: 'recording', target: A, startedAt: 2 });
    s = at(s, { type: 'stop', now: 3002 });
    expect(s).toEqual({ kind: 'stopping', target: A, durationMs: 3000 });
    s = at(s, { type: 'stopped', uri: 'file:///take.m4a' });
    expect(s).toEqual({ kind: 'review', target: A, take: { uri: 'file:///take.m4a', durationMs: 3000 }, error: null });
    s = at(s, { type: 'send' });
    expect(s).toMatchObject({ kind: 'sending', target: A });
    s = at(s, { type: 'sent', text: 'hello', injected: true });
    expect(s).toEqual({ kind: 'done', target: A, message: 'sent: hello' });
  });

  it('never sends by itself: stopping, even at the limit, only leads to review', () => {
    const s = at(recorded(0), { type: 'tick', now: MAX_RECORDING_MS });
    expect(s).toEqual({ kind: 'stopping', target: A, durationMs: MAX_RECORDING_MS });
    expect(at(s, { type: 'stopped', uri: 'file:///t' }).kind).toBe('review');
  });

  it('discard throws the take away; it works only in review', () => {
    expect(at(reviewing(), { type: 'discard' })).toEqual({ kind: 'idle' });
    expect(at(recorded(), { type: 'discard' }).kind).toBe('recording');
  });

  it('a failed send goes back to review with the take and the reason', () => {
    const s = at(reviewing(), { type: 'send' }, { type: 'failed', message: 'session ended', transcript: 'my words' });
    expect(s).toMatchObject({ kind: 'review', take: { uri: 'file:///take.m4a' }, error: 'session ended — you said: my words' });
    expect(at(s, { type: 'send' }).kind).toBe('sending');
  });

  it('says nothing was heard for an empty transcript', () => {
    const s = at(reviewing(), { type: 'send' }, { type: 'sent', text: '', injected: false });
    expect(s).toEqual({ kind: 'done', target: A, message: 'nothing heard' });
  });

  it('an empty recording is an error, not a review', () => {
    const s = at(recorded(), { type: 'stop', now: 5 }, { type: 'stopped', uri: null });
    expect(s).toEqual({ kind: 'error', target: A, message: 'nothing was recorded' });
  });

  it('turns a refused permission into an error, not a stuck state', () => {
    const s = at(initialVoice, { type: 'record', now: 1, target: A }, { type: 'denied' });
    expect(s).toEqual({ kind: 'error', target: A, message: 'microphone permission was refused' });
  });

  it('one message at a time: record is ignored until the current one is sent or discarded', () => {
    expect(at(recorded(), { type: 'record', now: 9, target: B })).toMatchObject({ kind: 'recording', target: A });
    expect(at(reviewing(), { type: 'record', now: 9, target: B }).kind).toBe('review');
    expect(canRecord(reviewing())).toBe(false);
    const done = at(reviewing(), { type: 'send' }, { type: 'sent', text: 'x', injected: true });
    expect(canRecord(done)).toBe(true);
    expect(at(done, { type: 'record', now: 9, target: B })).toEqual({ kind: 'asking', target: B });
  });

  it('abandon throws away a take in progress or under review, but not one being sent', () => {
    expect(at(initialVoice, { type: 'record', now: 1, target: A }, { type: 'abandon' })).toEqual({ kind: 'idle' });
    expect(at(recorded(), { type: 'abandon' })).toEqual({ kind: 'idle' });
    expect(at(recorded(1), { type: 'stop', now: 2 }, { type: 'abandon' })).toEqual({ kind: 'idle' });
    expect(at(reviewing(), { type: 'abandon' })).toEqual({ kind: 'idle' });
    expect(at(reviewing(), { type: 'send' }, { type: 'abandon' }).kind).toBe('sending');
  });

  it('backgrounding discards a recording but keeps a take under review, and spares the permission prompt', () => {
    expect(at(recorded(), { type: 'background' })).toEqual({ kind: 'idle' });
    expect(at(reviewing(), { type: 'background' }).kind).toBe('review');
    expect(at(initialVoice, { type: 'record', now: 1, target: A }, { type: 'background' }).kind).toBe('asking');
  });

  it('clear only dismisses an outcome', () => {
    const done = at(reviewing(), { type: 'send' }, { type: 'sent', text: 'x', injected: true });
    expect(at(done, { type: 'clear' })).toEqual({ kind: 'idle' });
    expect(at(reviewing(), { type: 'clear' }).kind).toBe('review');
  });

  it('a recording ticks until the limit', () => {
    expect(at(recorded(0), { type: 'tick', now: 1000 })).toMatchObject({ kind: 'recording', now: 1000 });
  });
});
