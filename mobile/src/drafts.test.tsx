import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import { checkField, forgetDrafts, keepChecks, readDraft, sendOnce, useDraft, useSending, writeDraft } from './drafts';

let draft: [string, (v: string) => void];
const Field = ({ repo, what }: { repo: string; what: string }) => { draft = useDraft(repo, what, ''); return null; };
let tree: ReactTestRenderer;
const show = (repo: string, what: string) => act(() => { tree = create(<Field repo={repo} what={what} />); });
afterEach(() => { act(() => tree.unmount()); forgetDrafts('a'); forgetDrafts('b'); });

it('is there again after the page went, for its own repo and check only', () => {
  show('a', 'check 5');
  act(() => draft[1]('half a note'));
  expect(draft[0]).toBe('half a note');
  act(() => tree.unmount());
  for (const [repo, what, is] of [['a', 'check 5', 'half a note'], ['a', 'check 6', ''], ['b', 'check 5', '']]) {
    show(repo, what);
    expect(draft[0]).toBe(is);
    act(() => tree.unmount());
  }
  show('a', 'check 5');
});

it('goes with its repo, and leaves the others', () => {
  writeDraft('a', 'room', 'one', '');
  writeDraft('b', 'room', 'two', '');
  show('a', 'room');
  act(() => forgetDrafts('a'));
  expect(draft[0]).toBe('');
  expect(readDraft('b', 'room', '')).toBe('two');
});

it('a note belongs to one round of a check: a reopened one starts empty', () => {
  const round = (id: number, note: string | null) => ({ id, note });
  writeDraft('a', checkField(round(5, null)), 'old', '');
  writeDraft('a', checkField(round(6, null)), 'other', '');
  writeDraft('a', 'room', 'hello', '');
  expect(readDraft('a', checkField(round(5, 'no spinner\nreopened: fixed')), '')).toBe('');
  // Seen gone from the list, it stays gone, whatever the next round says.
  keepChecks('a', [round(6, null)]);
  expect(readDraft('a', checkField(round(5, null)), '')).toBe('');
  expect(readDraft('a', checkField(round(6, null)), '')).toBe('other');
  expect(readDraft('a', 'room', '')).toBe('hello');
});

it('what is being sent is known to the next page too, and goes once', async () => {
  let state!: ReturnType<typeof useSending>;
  const Send = () => { state = useSending('a', 'room'); return null; };
  const open = () => act(() => { tree = create(<Send />); });
  let fail!: (e: Error) => void;
  const work = jest.fn(() => new Promise<void>((_ok, no) => { fail = no; }));
  open();
  act(() => { void sendOnce('a', 'room', work); });
  expect(state.busy).toBe(true);
  act(() => tree.unmount());
  open();
  expect(state.busy).toBe(true);
  await act(async () => { expect(await sendOnce('a', 'room', work)).toBe(false); });
  expect(work).toHaveBeenCalledTimes(1);
  await act(async () => fail(new ApiError('server', 'no answer')));
  expect(state).toEqual({ busy: false, error: 'no answer' });
  await act(async () => { expect(await sendOnce('a', 'room', async () => {})).toBe(true); });
  expect(state).toEqual({ busy: false, error: null });
});
