import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { forgetDrafts, readDraft, useDraft, writeDraft } from './drafts';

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
