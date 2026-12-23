import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { holdsRecording, leaveThen, useUnsent } from './unsent';

const mockDrop = jest.fn();
const mockHold = jest.fn();
const mockNav = { dispatch: jest.fn() };
const mockPrevent: { on: boolean; stopped: (e: { data: { action: object } }) => void } = { on: false, stopped: () => {} };
let mockAnswer = false;
const mockAsk = jest.fn(async (_o: { still: () => boolean }) => mockAnswer);
jest.mock('expo-router', () => ({ useNavigation: () => mockNav }));
jest.mock('expo-router/react-navigation', () => ({ usePreventRemove: (on: boolean, f: never) => { mockPrevent.on = on; mockPrevent.stopped = f; } }));
jest.mock('./askPerson', () => ({ askPerson: (_q: unknown, o: { still: () => boolean }) => mockAsk(o) }));

const Mic = ({ on }: { on: boolean }) => { useUnsent(on, { drop: mockDrop, hold: mockHold }); return null; };
let tree: ReactTestRenderer;
const show = (on: boolean) => act(() => { if (tree) tree.update(<Mic on={on} />); else tree = create(<Mic on={on} />); });
beforeEach(() => { jest.clearAllMocks(); mockAnswer = false; });
afterEach(() => { act(() => tree?.unmount()); tree = undefined as never; });

it('with nothing recorded nobody is asked', () => {
  show(false);
  const go = jest.fn();
  leaveThen(go, 'buzz');
  expect(go).toHaveBeenCalledTimes(1);
  expect(mockPrevent.on).toBe(false);
  expect(mockAsk).not.toHaveBeenCalled();
});

it('a tapped buzz asks before it throws a recording away, and only once', async () => {
  show(true);
  const go = jest.fn();
  await act(async () => leaveThen(go, 'buzz'));
  expect(mockAsk).toHaveBeenCalledTimes(1);
  expect(go).not.toHaveBeenCalled();
  mockAnswer = true;
  const closing = { type: 'POP_TO_TOP' };
  go.mockImplementation(() => mockPrevent.stopped({ data: { action: closing } }));
  await act(async () => leaveThen(go, 'buzz'));
  expect(mockAsk).toHaveBeenCalledTimes(2);
  expect(mockNav.dispatch.mock.calls).toEqual([[closing]]);
  expect(mockDrop).toHaveBeenCalledTimes(1);
});

it('so does Back', async () => {
  show(true);
  expect(mockPrevent.on).toBe(true);
  const back = { type: 'GO_BACK' };
  await act(async () => mockPrevent.stopped({ data: { action: back } }));
  expect(mockNav.dispatch).not.toHaveBeenCalled();
  mockAnswer = true;
  await act(async () => mockPrevent.stopped({ data: { action: back } }));
  expect(mockNav.dispatch.mock.calls).toEqual([[back]]);
});

it('once sent or gone it holds nothing', () => {
  show(true);
  expect(holdsRecording()).toBe(true);
  show(false);
  expect(holdsRecording()).toBe(false);
  show(true);
  act(() => tree.unmount());
  expect(holdsRecording()).toBe(false);
});

it('of several buzzes tapped while it asks, the last one opens', async () => {
  show(true);
  let settle!: (yes: boolean) => void;
  mockAsk.mockReturnValueOnce(new Promise((r) => { settle = r; }));
  const [first, last] = [jest.fn(), jest.fn()];
  leaveThen(first, 'buzz');
  leaveThen(last, 'buzz');
  await act(async () => settle(true));
  expect(mockAsk).toHaveBeenCalledTimes(1);
  expect(first).not.toHaveBeenCalled();
  expect(last).toHaveBeenCalledTimes(1);
});

it('Back and a buzz ask one question between them', async () => {
  show(true);
  let settle!: (yes: boolean) => void;
  mockAsk.mockReturnValueOnce(new Promise((r) => { settle = r; }));
  mockPrevent.stopped({ data: { action: { type: 'GO_BACK' } } });
  const go = jest.fn();
  leaveThen(go, 'buzz');
  expect(mockAsk).toHaveBeenCalledTimes(1);
  await act(async () => settle(true));
  expect(go).toHaveBeenCalledTimes(1);
  expect(mockNav.dispatch).not.toHaveBeenCalled();
});

it('a recording that ended while the app was away is no reason to ask, and the buzz opens', async () => {
  show(true);
  mockAsk.mockImplementationOnce(async ({ still }) => { show(false); return still(); });
  const go = jest.fn();
  await act(async () => leaveThen(go, 'buzz'));
  expect(go).toHaveBeenCalledTimes(1);
});

describe('while the question is open', () => {
  const settle: ((yes: boolean) => void)[] = [];
  const [first, second] = [jest.fn(), jest.fn()];
  beforeEach(() => {
    settle.length = 0;
    jest.useFakeTimers();
    mockAsk.mockImplementation(() => new Promise((r) => { settle.push(r); }));
    show(true);
    leaveThen(first, 'buzz');
  });
  afterEach(async () => { await act(async () => settle.forEach((f) => f(false))); mockAsk.mockImplementation(async () => mockAnswer); jest.useRealTimers(); });

  it('the recording is held, and the question has no time limit', () => {
    expect(mockHold).toHaveBeenCalledTimes(1);
    expect(mockAsk.mock.calls[0][0]).toMatchObject({ limit: false });
  });

  it('if the recording ends by itself the next buzz opens, and the old yes does nothing', async () => {
    show(false);
    leaveThen(second, 'buzz');
    expect(second).toHaveBeenCalledTimes(1);
    await act(async () => settle[0](true));
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it('a tap on a page shows that the question is not on the screen: it is put anew', async () => {
    jest.advanceTimersByTime(2000);
    leaveThen(second, 'page');
    expect(mockAsk).toHaveBeenCalledTimes(2);
    await act(async () => settle[0](true));
    expect(first).not.toHaveBeenCalled();
    expect(mockDrop).not.toHaveBeenCalled();
    await act(async () => settle[1](true));
    expect(second).toHaveBeenCalledTimes(1);
  });

  it('so does a buzz, once the question is old', () => {
    jest.advanceTimersByTime(60_000);
    leaveThen(second, 'buzz');
    expect(mockAsk).toHaveBeenCalledTimes(1);
    jest.advanceTimersByTime(61_000);
    leaveThen(second, 'buzz');
    expect(mockAsk).toHaveBeenCalledTimes(2);
  });
});
