import { Alert, AppState, Platform } from 'react-native';
import { askPerson } from './askPerson';

const Q = { title: 'Stop my-app?', body: 'It ends.', button: 'Stop' };
type Buttons = { text: string; onPress(): void }[];
const put: { buttons: Buttons; dismiss(): void }[] = [];
const app = { listeners: new Set<(s: string) => void>(), go(state: string) { Object.defineProperty(AppState, 'currentState', { value: state, configurable: true }); for (const f of [...app.listeners]) f(state); } };
const answer = async (p: Promise<boolean>) => { let is: boolean | undefined; void p.then((v) => { is = v; }); await jest.advanceTimersByTimeAsync(0); return is; };

beforeEach(() => {
  jest.useFakeTimers();
  put.length = 0;
  app.listeners.clear();
  app.go('active');
  jest.replaceProperty(Platform, 'OS', 'android');
  jest.spyOn(Alert, 'alert').mockImplementation((_t, _b, buttons, o) => { if (buttons) put.push({ buttons: buttons as Buttons, dismiss: o!.onDismiss! }); });
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_t, f) => { app.listeners.add(f as never); return { remove: () => app.listeners.delete(f as never) } as never; });
});
afterEach(() => { jest.restoreAllMocks(); jest.useRealTimers(); });

it('settles with what was pressed, and stops listening', async () => {
  const yes = askPerson(Q);
  put[0].buttons[1].onPress();
  expect(await answer(yes)).toBe(true);
  const no = askPerson(Q);
  put[1].dismiss();
  expect(await answer(no)).toBe(false);
  expect(app.listeners.size).toBe(0);
});

it('with the app away it asks once the app is back', async () => {
  app.go('background');
  const p = askPerson(Q);
  await jest.advanceTimersByTimeAsync(600_000);
  expect(put).toHaveLength(0);
  app.go('active');
  expect(put).toHaveLength(1);
  put[0].buttons[1].onPress();
  expect(await answer(p)).toBe(true);
});

it('asks nothing that has no point any more once the app is back', async () => {
  app.go('background');
  const p = askPerson(Q, { still: () => false });
  app.go('active');
  expect(put).toHaveLength(0);
  expect(await answer(p)).toBe(false);
});

it('a question that Android lost, as the app went away just then, is put again', async () => {
  const p = askPerson(Q);
  app.go('background');
  app.go('active');
  expect(put).toHaveLength(2);
  // If the first was there after all, Android takes it away for the second.
  put[0].dismiss();
  expect(await answer(p)).toBeUndefined();
  put[1].buttons[1].onPress();
  expect(await answer(p)).toBe(true);
});

it('one that has been on the screen stays there, and is not put twice', async () => {
  const p = askPerson(Q);
  await jest.advanceTimersByTimeAsync(5000);
  app.go('background');
  await jest.advanceTimersByTimeAsync(600_000);
  app.go('active');
  expect(put).toHaveLength(1);
  put[0].buttons[1].onPress();
  expect(await answer(p)).toBe(true);
});

it('an answer that never comes is a no, and one after that is nothing', async () => {
  const p = askPerson(Q);
  await jest.advanceTimersByTimeAsync(119_000);
  expect(await answer(p)).toBeUndefined();
  await jest.advanceTimersByTimeAsync(2000);
  expect(await answer(p)).toBe(false);
  put[0].buttons[1].onPress();
  expect(await answer(p)).toBe(false);
  expect((Alert.alert as jest.Mock).mock.calls[1]).toEqual(['That took too long', 'Nothing was changed.']);
  // A late no needs no words.
  put[0].buttons[0].onPress();
  expect(Alert.alert).toHaveBeenCalledTimes(2);
});

it('without a limit it waits for as long as it takes', async () => {
  const p = askPerson(Q, { limit: false });
  await jest.advanceTimersByTimeAsync(600_000);
  app.go('background');
  app.go('active');
  await jest.advanceTimersByTimeAsync(600_000);
  put[0].buttons[1].onPress();
  expect(await answer(p)).toBe(true);
});
