export interface AppStateLike {
  currentState: string;
  addEventListener(type: 'change', listener: (state: string) => void): { remove(): void };
}

/**
 * Calls `tick` now and every `intervalMs` while the app is active; pauses in
 * the background and ticks again on return. Returns a stop function.
 */
export function startPolling(tick: () => void, intervalMs: number, appState: AppStateLike): () => void {
  let timer: ReturnType<typeof setInterval> | null = null;

  const pause = () => {
    if (timer) clearInterval(timer);
    timer = null;
  };
  const resume = () => {
    pause();
    tick();
    timer = setInterval(tick, intervalMs);
  };

  if (appState.currentState === 'active') resume();
  const sub = appState.addEventListener('change', (state) => (state === 'active' ? resume() : pause()));

  return () => {
    pause();
    sub.remove();
  };
}
