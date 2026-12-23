import { ApiError, type ChatMessage } from './api';
import { mergeChat, type Chat } from './chat';
import { forgetDrafts, readDraft, writeDraft } from './drafts';
import { draftField, readTyped, sendTyped, takeLanded } from './typed';

const R = 'repo', S = 's1';
const owner = (seq: number, markdown: string): ChatMessage => ({ id: `u${seq}`, seq, who: 'owner', markdown, at: '2026-12-23T12:00:00Z', final: true, segments: [] });
const chat = (messages: ChatMessage[] = [], id = 'A', n = 1): Chat => mergeChat(null, { chat: id, messages, state: 'idle', complete: true, questions: [] }, { n, at: 0, after: 0 });
const type = (text: string) => writeDraft(R, draftField(S), text, '');
const field = () => readDraft(R, draftField(S), '');
const shown = () => readTyped(R, S).mine.map((m) => [m.text, m.state]);
const note = () => readTyped(R, S).note?.text;
function wire() {
  let ok!: () => void, no!: (e: unknown) => void;
  const send = jest.fn((_text: string) => new Promise<void>((y, n) => { ok = y; no = n; }));
  return { send, ok: () => ok(), no: (e: unknown) => no(e) };
}
const go = (send: (t: string) => Promise<void>, c = chat()) => sendTyped({ repo: R, session: S, chat: c, how: 'HOW', send });
afterEach(() => forgetDrafts(R));

it('is shown as being sent at once, and goes when the computer shows it', async () => {
  const w = wire();
  type('  run it ');
  const p = go(w.send, chat([owner(3, 'run it')]));
  expect([field(), shown()]).toEqual(['', [['run it', 'sending']]]);
  w.ok();
  await p;
  expect(shown()).toEqual([['run it', 'sent']]);
  takeLanded(R, S, chat([owner(3, 'run it')]));
  expect(shown()).toHaveLength(1);
  takeLanded(R, S, chat([owner(3, 'run it'), owner(4, 'run it')]));
  expect(shown()).toEqual([]);
});

it('two taps send once, also from the page opened again; an empty field sends nothing', async () => {
  const w = wire();
  type('go');
  void go(w.send); void go(w.send);
  type('more');
  void go(w.send);
  expect(w.send.mock.calls).toEqual([['go']]);
  expect(field()).toBe('more');
  type('   ');
  w.ok();
  await go(w.send);
  expect(w.send).toHaveBeenCalledTimes(1);
});

it('refused: the text is back in the field with the reason, before what was typed since', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  type('and then');
  w.no(Object.assign(new ApiError('server', 'x'), { reason: 'question_open' }));
  await p;
  expect([field(), shown(), note()]).toEqual(['go\nand then', [], 'Not sent: Claude’s question comes first. If you see none here, wait a moment or look in the terminal.']);
  // The next try takes the reason away.
  void go(w.send);
  expect(note()).toBeUndefined();
  expect(w.send).toHaveBeenCalledTimes(2);
});

it('no answer in time: says that nobody knows, sends nothing by itself, and clears the field if it did arrive', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  w.no(new ApiError('unreachable', 'x'));
  await p;
  expect(field()).toBe('go');
  expect(note()).toContain('It is not known whether your message arrived');
  takeLanded(R, S, chat());
  expect(field()).toBe('go');
  takeLanded(R, S, chat([owner(1, 'go')]));
  expect([field(), note(), w.send.mock.calls.length]).toEqual(['', undefined, 1]);
});

it('arrived after all, but the person had gone on typing: their words stay', async () => {
  type('go');
  await go(() => Promise.reject(new ApiError('unreachable', 'x')));
  type('go now');
  takeLanded(R, S, chat([owner(1, 'go')]));
  expect([field(), note()]).toEqual(['go now', undefined]);
});

it('the chat had it before the answer was lost: it is not given back', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  takeLanded(R, S, chat([owner(1, 'go')]));
  w.no(new ApiError('unreachable', 'x'));
  await p;
  expect([field(), shown(), note()]).toEqual(['', [], undefined]);
});

it('the same words twice: the message of the first does not take the second away, whose refusal gives it back', async () => {
  type('yes');
  await go(async () => {});
  const w = wire();
  type('yes');
  const p = go(w.send);
  const c = chat([owner(1, 'yes')]);
  takeLanded(R, S, c);
  takeLanded(R, S, c);
  expect(shown()).toEqual([['yes', 'sending']]);
  w.no(Object.assign(new ApiError('server', 'x'), { reason: 'question_open' }));
  await p;
  expect([field(), shown()]).toEqual(['yes', []]);
  expect(note()).toContain('Not sent');
});

it('one still being sent is only marked by a message of its words; a refusal gives it back all the same', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  takeLanded(R, S, chat([owner(1, 'go')]));
  expect(readTyped(R, S).mine).toMatchObject([{ text: 'go', state: 'sending', shown: true }]);
  w.no(Object.assign(new ApiError('server', 'x'), { reason: 'not_foreground' }));
  await p;
  expect([field(), shown()]).toEqual(['go', []]);
  expect(note()).toContain('Not sent');
});

it('marked and then taken by the computer: nothing of it stays', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  takeLanded(R, S, chat([owner(1, 'go')]));
  w.ok();
  await p;
  expect([field(), shown(), note()]).toEqual(['', [], undefined]);
});

it('a command of Claude Code never comes back as a message, so it is not kept waiting for', async () => {
  type('/compact');
  await go(async () => {});
  expect(shown()).toEqual([]);
});

it('a repo that left the phone meanwhile gets nothing back', async () => {
  const w = wire();
  type('go');
  const p = go(w.send);
  forgetDrafts(R);
  w.no(new ApiError('server', 'x'));
  await p;
  expect([field(), shown()]).toEqual(['', []]);
});
