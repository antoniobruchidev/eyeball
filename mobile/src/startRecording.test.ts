import { startRecording } from './startRecording';

function deps(over: Partial<Parameters<typeof startRecording>[0]> = {}) {
  return {
    requestPermission: jest.fn(async () => true),
    setMode: jest.fn(async () => {}),
    prepare: jest.fn(async () => {}),
    record: jest.fn(),
    stop: jest.fn(async () => {}),
    isBackground: jest.fn(() => false),
    ...over,
  };
}

describe('startRecording', () => {
  it('records when granted and never cancelled', async () => {
    const d = deps();
    await expect(startRecording(d, () => false)).resolves.toBe('recording');
    expect(d.record).toHaveBeenCalledTimes(1);
    expect(d.stop).not.toHaveBeenCalled();
  });

  it('never prepares or records when cancelled before the permission resolves', async () => {
    let cancelled = false;
    const d = deps({ requestPermission: jest.fn(async () => { cancelled = true; return true; }) });
    await expect(startRecording(d, () => cancelled)).resolves.toBe('cancelled');
    expect(d.setMode).not.toHaveBeenCalled();
    expect(d.prepare).not.toHaveBeenCalled();
    expect(d.record).not.toHaveBeenCalled();
  });

  it('never records when cancelled between prepare and record', async () => {
    let cancelled = false;
    const d = deps({ prepare: jest.fn(async () => { cancelled = true; }) });
    await expect(startRecording(d, () => cancelled)).resolves.toBe('cancelled');
    expect(d.record).not.toHaveBeenCalled();
  });

  it('stops the recorder when cancelled right after record', async () => {
    let cancelled = false;
    const d = deps({ record: jest.fn(() => { cancelled = true; }) });
    await expect(startRecording(d, () => cancelled)).resolves.toBe('cancelled');
    expect(d.record).toHaveBeenCalledTimes(1);
    expect(d.stop).toHaveBeenCalledTimes(1);
  });

  it('does not record when the permission is granted while the app is in the background', async () => {
    let background = false;
    const d = deps({
      requestPermission: jest.fn(async () => { background = true; return true; }),
      isBackground: jest.fn(() => background),
    });
    await expect(startRecording(d, () => false)).resolves.toBe('cancelled');
    expect(d.setMode).not.toHaveBeenCalled();
    expect(d.prepare).not.toHaveBeenCalled();
    expect(d.record).not.toHaveBeenCalled();
  });

  it('does not prepare or record when denied', async () => {
    const d = deps({ requestPermission: jest.fn(async () => false) });
    await expect(startRecording(d, () => false)).resolves.toBe('denied');
    expect(d.prepare).not.toHaveBeenCalled();
    expect(d.record).not.toHaveBeenCalled();
  });

  it('attempts a stop and propagates the error when prepare throws', async () => {
    const d = deps({ prepare: jest.fn(async () => { throw new Error('boom'); }) });
    await expect(startRecording(d, () => false)).rejects.toThrow('boom');
    expect(d.stop).toHaveBeenCalledTimes(1);
  });

  it('still propagates the original error when the stop itself fails', async () => {
    const d = deps({
      prepare: jest.fn(async () => { throw new Error('boom'); }),
      stop: jest.fn(async () => { throw new Error('stop failed'); }),
    });
    await expect(startRecording(d, () => false)).rejects.toThrow('boom');
  });
});
