import { isRecording, setRecording, subscribeRecording } from './micState';

afterEach(() => setRecording(false));

describe('micState', () => {
  it('starts not recording and follows setRecording', () => {
    expect(isRecording()).toBe(false);
    setRecording(true);
    expect(isRecording()).toBe(true);
    setRecording(false);
    expect(isRecording()).toBe(false);
  });
  it('notifies subscribers on change only', () => {
    const seen: boolean[] = [];
    const off = subscribeRecording((on) => seen.push(on));
    setRecording(true);
    setRecording(true);
    setRecording(false);
    expect(seen).toEqual([true, false]);
    off();
  });
  it('stops notifying after unsubscribe', () => {
    const fn = jest.fn();
    const off = subscribeRecording(fn);
    off();
    setRecording(true);
    expect(fn).not.toHaveBeenCalled();
  });
  it('a throwing subscriber does not block the others', () => {
    const fn = jest.fn();
    const a = subscribeRecording(() => { throw new Error('boom'); });
    const b = subscribeRecording(fn);
    setRecording(true);
    expect(fn).toHaveBeenCalledWith(true);
    a(); b();
  });
});
