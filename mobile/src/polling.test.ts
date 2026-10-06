import { startPolling, type AppStateLike } from './polling';

function fakeAppState(initial: string) {
  let listener: ((s: string) => void) | null = null;
  const removed = jest.fn();
  const appState: AppStateLike = {
    currentState: initial,
    addEventListener: (_type, fn) => {
      listener = fn;
      return { remove: removed };
    },
  };
  return { appState, emit: (s: string) => listener?.(s), removed };
}

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

it('ticks at once and then every interval while active', () => {
  const tick = jest.fn();
  const { appState } = fakeAppState('active');
  startPolling(tick, 5000, appState);
  expect(tick).toHaveBeenCalledTimes(1);
  jest.advanceTimersByTime(15000);
  expect(tick).toHaveBeenCalledTimes(4);
});

it('pauses in the background and resumes with an immediate tick', () => {
  const tick = jest.fn();
  const { appState, emit } = fakeAppState('active');
  startPolling(tick, 5000, appState);
  emit('background');
  jest.advanceTimersByTime(20000);
  expect(tick).toHaveBeenCalledTimes(1);
  emit('active');
  expect(tick).toHaveBeenCalledTimes(2);
  jest.advanceTimersByTime(5000);
  expect(tick).toHaveBeenCalledTimes(3);
});

it('does not double the interval when active is reported twice', () => {
  const tick = jest.fn();
  const { appState, emit } = fakeAppState('active');
  startPolling(tick, 5000, appState);
  emit('active');
  tick.mockClear();
  jest.advanceTimersByTime(5000);
  expect(tick).toHaveBeenCalledTimes(1);
});

it('does not tick when started in the background', () => {
  const tick = jest.fn();
  const { appState } = fakeAppState('background');
  startPolling(tick, 5000, appState);
  jest.advanceTimersByTime(10000);
  expect(tick).not.toHaveBeenCalled();
});

it('stop clears the timer and the listener', () => {
  const tick = jest.fn();
  const { appState, removed } = fakeAppState('active');
  const stop = startPolling(tick, 5000, appState);
  stop();
  jest.advanceTimersByTime(20000);
  expect(tick).toHaveBeenCalledTimes(1);
  expect(removed).toHaveBeenCalled();
});
