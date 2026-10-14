export interface RecordingDeps {
  requestPermission: () => Promise<boolean>;
  setMode: () => Promise<void>;
  prepare: () => Promise<void>;
  record: () => void;
  stop: () => Promise<void>;
}

/** The permission-to-record chain, cancellable at every await. If the owner
 * backgrounds the app or leaves the screen meanwhile, it never starts a
 * recording nobody could stop; one that already started is stopped. */
export async function startRecording(
  deps: RecordingDeps,
  isCancelled: () => boolean,
): Promise<'recording' | 'denied' | 'cancelled'> {
  try {
    const granted = await deps.requestPermission();
    if (isCancelled()) return 'cancelled';
    if (!granted) return 'denied';
    await deps.setMode();
    if (isCancelled()) return 'cancelled';
    await deps.prepare();
    if (isCancelled()) return 'cancelled';
    deps.record();
    if (isCancelled()) {
      await deps.stop().catch(() => {});
      return 'cancelled';
    }
    return 'recording';
  } catch (e) {
    await deps.stop().catch(() => {});
    throw e;
  }
}
