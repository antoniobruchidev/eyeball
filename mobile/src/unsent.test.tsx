import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { holdsRecording, leaveThen, useUnsent } from './unsent';

const mockNav = { dispatch: jest.fn() };
const mockPrevent: { on: boolean; stopped: (e: { data: { action: object } }) => void } = { on: false, stopped: () => {} };
let mockAnswer = false;
const mockAsk = jest.fn(async () => mockAnswer);
jest.mock('expo-router', () => ({ useNavigation: () => mockNav }));
jest.mock('expo-router/react-navigation', () => ({ usePreventRemove: (on: boolean, f: never) => { mockPrevent.on = on; mockPrevent.stopped = f; } }));
jest.mock('./askPerson', () => ({ askPerson: () => mockAsk() }));

const Mic = ({ on }: { on: boolean }) => { useUnsent(on); return null; };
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
