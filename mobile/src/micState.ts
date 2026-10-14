/** Whether the voice mic is recording, shared so the reply sheet never
 * speaks into an open microphone (the phone would record Claude's own
 * reply and send it back as the next prompt). */
let recording = false;
const listeners = new Set<(on: boolean) => void>();

export function setRecording(on: boolean): void {
  if (recording === on) return;
  recording = on;
  for (const fn of [...listeners]) {
    try { fn(on); } catch { /* one bad subscriber must not block the rest */ }
  }
}

export const isRecording = (): boolean => recording;

export function subscribeRecording(fn: (on: boolean) => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
