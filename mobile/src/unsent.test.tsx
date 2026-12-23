import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { holdsRecording, leaveThen, useUnsent } from './unsent';

const mockDrop = jest.fn();
const mockNav = { dispatch: jest.fn() };
const mockPrevent: { on: boolean; stopped: (e: { data: { action: object } }) => void } = { on: false, stopped: () => {} };
let mockAnswer = false;
const mockAsk = jest.fn(async (_still: () => boolean) => mockAnswer);
jest.mock('expo-router', () => ({ useNavigation: () => mockNav }));
jest.mock('expo-router/react-navigation', () => ({ usePreventRemove: (on: boolean, f: never) => { mockPrevent.on = on; mockPrevent.stopped = f; } }));
jest.mock('./askPerson', () => ({ askPerson: (_q: unknown, still: () => boolean) => mockAsk(still) }));

const Mic = ({ on }: { on: boolean }) => { useUnsent(on, mockDrop); return null; };
let tree: ReactTestRenderer;
const show = (on: boolean) => act(() => { if (tree) tree.update(<Mic on={on} />); else tree = create(<Mic on={on} />); });
beforeEach(() => { jest.clearAllMocks(); mockAnswer = false; });
afterEach(() => { act(() => tree?.unmount()); tree = undefined as never; });

it('with nothing recorded nobody is asked', () => {
  show(false);
  const go = jest.fn();
  leaveThen(go);
  expect(go).toHaveBeenCalledTimes(1);
  expect(mockPrevent.on).toBe(false);
  expect(mockAsk).not.toHaveBeenCalled();
});

it('a tapped buzz asks before it throws a recording away, and only once', async () => {
  show(true);
  const go = jest.fn();
  await act(async () => leaveThen(go));
  expect(mockAsk).toHaveBeenCalledTimes(1);
  expect(go).not.toHaveBeenCalled();
  mockAnswer = true;
  const closing = { type: 'POP_TO_TOP' };
  go.mockImplementation(() => mockPrevent.stopped({ data: { action: closing } }));
  await act(async () => leaveThen(go));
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
  leaveThen(first);
  leaveThen(last);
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
  leaveThen(go);
  expect(mockAsk).toHaveBeenCalledTimes(1);
  await act(async () => settle(true));
  expect(go).toHaveBeenCalledTimes(1);
  expect(mockNav.dispatch).not.toHaveBeenCalled();
});

it('a recording that ended while the app was away is no reason to ask, and the buzz opens', async () => {
  show(true);
  mockAsk.mockImplementationOnce(async (still) => { show(false); return still(); });
  const go = jest.fn();
  await act(async () => leaveThen(go));
  expect(go).toHaveBeenCalledTimes(1);
});
