export interface AppStateLike {
  currentState: string;
  addEventListener(type: 'change', listener: (state: string) => void): { remove(): void };
}

interface Startable {
  start(): void;
  stop(): void;
}

/** Keeps one connection alive only while the app is in the foreground: it is
 * stopped on 'background' and a fresh one is started on return to 'active'
 * (the new attach replays the screen, which resyncs the view). 'inactive'
 * (iOS overlays) counts as still in the app. Returns the cleanup. */
export function runWhileForeground(make: () => Startable, appState: AppStateLike): () => void {
  let current: Startable | null = null;
  const open = () => {
    if (current) return;
    current = make();
    current.start();
  };
  const close = () => {
    current?.stop();
    current = null;
  };
  if (appState.currentState !== 'background') open();
  const sub = appState.addEventListener('change', (s) => {
    if (s === 'background') close();
    else if (s === 'active') open();
  });
  return () => {
    sub.remove();
    close();
  };
}
