import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { useSteady } from './useSteady';

let steady: ReturnType<typeof useSteady<string>>;
function Probe({ value }: { value: string }) { steady = useSteady(value); return null; }
let tree: ReactTestRenderer;
const give = (value: string) => act(() => { tree.update(<Probe value={value} />); });

beforeEach(() => { jest.useFakeTimers(); act(() => { tree = create(<Probe value="a" />); }); });
afterEach(() => { act(() => tree.unmount()); jest.useRealTimers(); });

it('follows the value, but not under a finger', () => {
  give('b');
  expect(steady.shown).toBe('b');
  act(() => steady.touch.onTouchStart());
  give('c');
  expect(steady.shown).toBe('b');
  act(() => steady.touch.onTouchEnd());
  // The press is handled as the finger lifts.
  expect(steady.shown).toBe('b');
  act(() => { jest.advanceTimersByTime(200); });
  expect(steady.shown).toBe('c');
});

it('a second touch right after keeps what is shown; one that never ends lets go by itself', () => {
  act(() => steady.touch.onTouchStart());
  give('b');
  act(() => steady.touch.onTouchEnd());
  act(() => steady.touch.onTouchStart());
  act(() => { jest.advanceTimersByTime(1000); });
  expect(steady.shown).toBe('a');
  act(() => { jest.advanceTimersByTime(5000); });
  expect(steady.shown).toBe('b');
});
