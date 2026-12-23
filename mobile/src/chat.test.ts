import { ApiError, VoiceUploadError, type ChatMessage, type ChatPage, type InboxItem, type Question } from './api';
import { atEnd, blockOf, chatPlace, firstLine, gapText, landed, matchReplies, mergeChat, refusalOf, timeline, voiceRefusal, type Mine } from './chat';

const T = Date.parse('2026-12-23T12:00:00Z');
const at = (s: number) => new Date(T + s * 1000).toISOString();
const msg = (id: string, seq: number, s: number, markdown = id, over: Partial<ChatMessage> = {}): ChatMessage => ({ id, seq, who: 'claude', markdown, at: at(s), final: true, segments: [], ...over });
const page = (messages: ChatMessage[], over: Partial<ChatPage> = {}): ChatPage => ({ chat: 'A', messages, state: 'idle', questions: [], complete: true, ...over });
const read = (n: number, after = 0) => ({ n, at: n * 1000, after });
const texts = (c: { messages: ChatMessage[] }) => c.messages.map((m) => m.markdown);

describe('mergeChat', () => {
  it('a growing message is replaced, not doubled, and keeps its place although its seq grew', () => {
    const a = mergeChat(null, page([msg('m1', 1, 0, 'Hel'), msg('m2', 2, 5, 'You', { who: 'owner' })]), read(1));
    const b = mergeChat(a, page([msg('m1', 3, 0, 'Hello')]), read(2, 2));
    expect(texts(b)).toEqual(['Hello', 'You']);
    expect(b.after).toBe(3);
  });
  it('the order is by time, then by seq', () => {
    expect(texts(mergeChat(null, page([msg('late', 1, 9), msg('b', 3, 5), msg('a', 2, 5)]), read(1)))).toEqual(['a', 'b', 'late']);
  });
  it('another conversation drops the messages, and is read once more from its beginning', () => {
    const a = mergeChat(null, page([msg('m1', 7, 0)]), read(1));
    // One taken up again keeps messages whose seq the phone has passed.
    const b = mergeChat(a, page([], { chat: 'B' }), read(2, 7));
    expect(texts(b)).toEqual([]);
    expect(b.after).toBe(0);
    const c = mergeChat(b, page([msg('kept', 6, 1)], { chat: 'B' }), read(3, 0));
    expect(texts(c)).toEqual(['kept']);
    expect(c.after).toBe(6);
  });
  it('an answer that arrives late undoes nothing', () => {
    const q = { id: 'q1' } as Question;
    const a = mergeChat(null, page([msg('m1', 5, 0, 'Hello')], { state: 'working', questions: [q] }), read(2));
    const late = mergeChat(a, page([msg('m1', 1, 0, 'Hel'), msg('m0', 2, -5, 'first')]), read(1));
    expect(texts(late)).toEqual(['first', 'Hello']);
    expect(late).toMatchObject({ after: 5, working: true, questions: [q], read: { n: 2 } });
    expect(mergeChat(a, page([msg('old', 9, 0)], { chat: 'before' }), read(1))).toBe(a);
  });
});

const item = (id: string, kind: InboxItem['kind'], s: number, first_line = '', over: Partial<InboxItem> = {}): InboxItem => ({ id, kind, session_id: 's', created_at: at(s), first_line, message: null, path: null, checkout: null, reason: null, is_dir: false, ...over });

describe('the replies of the inbox in the chat', () => {
  it('firstLine is the one the computer makes', () => {
    expect(firstLine('\n\n## **Done**\nmore')).toBe('Done**');
    expect(firstLine('- a')).toBe('a');
    expect(firstLine(`${'é'.repeat(130)}`)).toHaveLength(120);
    expect(firstLine('  ')).toBe('');
  });
  it('each goes with the message that was there when it came', () => {
    const messages = [msg('m1', 1, 0, 'Done.'), msg('u', 2, 10, 'Done.', { who: 'owner' }), msg('m2', 3, 20, 'Done.\nAll of it'), msg('m3', 4, 40, 'Other')];
    expect([...matchReplies(messages, [item('r1', 'reply', 3, 'Done.'), item('r2', 'reply', 25, 'Done.'), item('r3', 'reply', 30, 'Lost')])]).toEqual([['r2', 'm2'], ['r1', 'm1']]);
  });
  it('not with an old message of the same first line', () => {
    expect([...matchReplies([msg('old', 1, 0, 'Done.\n\nFirst thing')], [item('r9', 'reply', 7200, 'Done.')])]).toEqual([]);
    // Claude's time is when it began to write, the reply's when it had finished.
    expect([...matchReplies([msg('long', 1, 0, 'Done.')], [item('r9', 'reply', 100, 'Done.')])]).toEqual([['r9', 'long']]);
  });
  it('the timeline: a matched reply is its message, the others and the files stand at their time, what is being sent last', () => {
    const mine: Mine[] = [{ id: 1, text: 'go', state: 'sending', after: 2, chat: 'A' }, { id: 2, text: 'lost?', state: 'unknown', after: 2, chat: 'A' }];
    const lines = timeline([msg('m1', 1, 0, 'Done.'), msg('m2', 2, 50, 'Then')], [item('r1', 'reply', 3, 'Done.'), item('r0', 'reply', 20, 'Before the update'), item('f', 'file', 30), item('p', 'permission', 30)], mine);
    expect(lines.map((l) => [l.kind, l.id, l.kind === 'message' ? l.item : null])).toEqual([
      ['message', 'm1', 'r1'], ['reply', 'r0', null], ['file', 'f', null], ['message', 'm2', null], ['mine', 'mine 1', null],
    ]);
  });
});

describe('a typed message', () => {
  const mine = (id: number, text: string, over: Partial<Mine> = {}): Mine => ({ id, text, state: 'sent', after: 5, chat: 'A', ...over });
  const said = (seq: number, text: string) => msg(`u${seq}`, seq, seq, text, { who: 'owner' });
  const chat = (messages: ChatMessage[], id = 'A') => mergeChat(null, page(messages, { chat: id }), read(1));
  const gone = (...a: Parameters<typeof landed>) => landed(...a).ids;
  it('has landed once the computer has it, whatever became of its blank space', () => {
    expect(landed([mine(1, 'do  it\n\nnow')], chat([said(6, 'do it\nnow ')]))).toEqual({ ids: [1], spent: ['u6'] });
  });
  it('the computer takes control characters out, so what stood around them joins', () => {
    expect(gone([mine(1, 'a\x07b\x9b c\rd')], chat([said(6, 'ab cd')]))).toEqual([1]);
  });
  it('an older one of the same words is not it', () => {
    expect(gone([mine(1, 'yes')], chat([said(5, 'yes'), msg('c', 8, 9, 'yes')]))).toEqual([]);
  });
  it('one message is one of two alike, the older; and it is not the other one at the next look either', () => {
    const two = [mine(1, 'yes'), mine(2, 'yes', { state: 'sending' })];
    const c = chat([said(6, 'yes')]);
    expect(landed(two, c)).toEqual({ ids: [1], spent: ['u6'] });
    expect(landed([two[1]], c, ['u6'])).toEqual({ ids: [], spent: ['u6'] });
    expect(gone(two, chat([said(6, 'yes'), said(7, 'yes')]))).toEqual([1, 2]);
  });
  it('several that Claude took together have all landed, where the message is made of them', () => {
    expect(gone([mine(1, 'ok'), mine(2, 'and that'), mine(3, 'third')], chat([said(6, 'ok\nand that')]))).toEqual([1, 2]);
    expect(gone([mine(1, 'yes'), mine(2, 'yes')], chat([said(6, 'yes\nyes')]))).toEqual([1, 2]);
    expect(gone([mine(1, 'a'), mine(2, 'a\nb')], chat([said(6, 'a\nb')]))).toEqual([2]);
  });
  it('words, or a line, inside another message are not it', () => {
    expect(gone([mine(1, 'ok')], chat([said(6, 'look')]))).toEqual([]);
    expect(gone([mine(1, 'yes')], chat([said(6, 'first\nyes\nlast')]))).toEqual([]);
  });
  it('one that Claude took together with other words goes once Claude has replied to those', () => {
    const merged = said(7, 'ok\nand what I typed at the desk');
    expect(gone([mine(1, 'ok')], chat([msg('c0', 6, 6, 'The turn before'), merged]))).toEqual([]);
    expect(gone([mine(1, 'ok')], chat([merged, msg('c1', 8, 8, 'Do', { final: false })]))).toEqual([]);
    expect(landed([mine(1, 'ok')], chat([merged, msg('c1', 8, 8, 'Done')]))).toEqual({ ids: [1], spent: [] });
    // Only one that was taken: the others still have their answer to come, or their text in the field.
    expect(gone([mine(1, 'ok', { state: 'sending' }), mine(2, 'ok', { state: 'unknown' })], chat([merged, msg('c1', 8, 8, 'Done')]))).toEqual([]);
  });
  it('one that has its message takes no second', () => {
    expect(landed([mine(1, 'yes', { state: 'sending', shown: true })], chat([said(7, 'yes')]))).toEqual({ ids: [], spent: [] });
  });
  it('one sent waits no longer when the conversation was replaced; one that nobody knows of does', () => {
    expect(gone([mine(1, 'a'), mine(2, 'b', { state: 'unknown' }), mine(3, 'c', { state: 'sending' })], chat([], 'B'))).toEqual([1]);
  });
});

describe('refusalOf: why a message was not sent', () => {
  const refused = (reason: string) => Object.assign(new ApiError('server', 'the words of the computer'), { reason });
  it.each([
    ['question_open', 'Not sent: Claude’s question comes first. If you see none here, wait a moment or look in the terminal.', 'terminal'],
    ['not_foreground', 'Not sent: Claude is not in front in its terminal.', 'terminal'],
    ['hooks_old', 'Not sent: this Claude was started before the repo was made ready for the phone chat. HOW', null],
    ['something_new', 'Not sent: the words of the computer', null],
  ])('%s', (reason, text, to) => {
    expect(refusalOf(refused(reason), 'HOW')).toEqual({ known: true, note: { text, to, reason } });
  });
  it('an unlock that ran out, and a computer without a password', () => {
    expect(refusalOf(new ApiError('locked', 'x', 'locked'), '')).toMatchObject({ known: true, note: { text: 'Not sent: the terminal was locked again. Unlock it, then tap Send.' } });
    expect(refusalOf(new ApiError('locked', 'Set a terminal password on the computer first: eyeball terminal-password', 'no_password'), '').note.text)
      .toBe('Not sent: Set a terminal password on the computer first: eyeball terminal-password');
  });
  it('no answer: nobody knows', () => {
    expect(refusalOf(new ApiError('unreachable', 'x'), '')).toMatchObject({ known: false, note: { text: 'It is not known whether your message arrived. Look in the terminal before you send it again.', to: 'terminal' } });
  });
});

it('voiceRefusal: the same words for a spoken message, with what was understood', () => {
  expect(voiceRefusal(new VoiceUploadError('x', 'run it', 'question_open'), 'HOW')).toEqual({ message: 'Not sent: Claude’s question comes first. If you see none here, wait a moment or look in the terminal.', transcript: 'run it' });
  expect(voiceRefusal(new VoiceUploadError('x', 'run it', 'hooks_old'), 'HOW')).toEqual({ message: 'Not sent: this Claude was started before the repo was made ready for the phone chat. HOW', transcript: 'run it' });
  expect(voiceRefusal(new VoiceUploadError('no voice here', null), 'HOW')).toEqual({ message: 'no voice here', transcript: null });
  expect(voiceRefusal(new ApiError('unreachable', 'x'), 'HOW').message).toContain('It is not known whether your message arrived');
});

describe('blockOf: when nothing may be written', () => {
  const q = (over: Partial<Question> = {}) => ({ id: 'q', hidden: false, answerable: true, ...over }) as Question;
  it('nothing open', () => { expect(blockOf([])).toBeNull(); });
  it('a question on a card', () => { expect(blockOf([q()])).toEqual({ text: 'Answer Claude’s question first. It is just above.', terminal: false }); });
  it('one that was put away, or that only the terminal takes, leads there', () => {
    expect(blockOf([q({ hidden: true })])).toEqual({ text: 'Answer Claude’s question first. It waits in the terminal.', terminal: true });
    expect(blockOf([q({ answerable: false })])?.terminal).toBe(true);
  });
});

describe('gapText: why the chat is not all of it', () => {
  const HOW = 'HOW';
  it('says nothing when it is all there', () => { expect(gapText({ complete: true, messages: 0, old: false, replies: 0 }, HOW)).toBeNull(); });
  it('a conversation that was continued', () => {
    expect(gapText({ complete: false, messages: 0, old: false, replies: 0 }, HOW)).toBe('Earlier messages are in the terminal.');
    expect(gapText({ complete: false, messages: 4, old: true, replies: 1 }, HOW)).toBe('Earlier messages are in the terminal.');
  });
  it('without the new hooks, known from the computer or from a reply that is not in the chat', () => {
    const only = 'Only finished replies show here. HOW';
    expect(gapText({ complete: false, messages: 0, old: true, replies: 0 }, HOW)).toBe(only);
    expect(gapText({ complete: false, messages: 0, old: false, replies: 1 }, HOW)).toBe(only);
  });
});

describe('chatPlace: what the Claude page opens', () => {
  it.each([
    [null, null, false, { kind: 'loading' }], [[], null, false, { kind: 'none' }], [['a'], null, false, { kind: 'chat', session: 'a' }],
    [['a', 'b'], null, false, { kind: 'list' }],
    // It stays with the one it opened, whatever starts or ends.
    [['a', 'b'], 'a', false, { kind: 'chat', session: 'a' }], [['b'], 'a', false, { kind: 'chat', session: 'a' }], [[], 'a', false, { kind: 'chat', session: 'a' }],
    [['a'], null, true, { kind: 'list' }], [[], null, true, { kind: 'none' }],
  ])('%j, opened %j, all %j', (live, opened, all, place) => {
    expect(chatPlace(live, opened, all)).toEqual(place);
  });
});

it('atEnd allows a little', () => {
  expect(atEnd({ offset: 0, view: 500, content: 300 })).toBe(true);
  expect(atEnd({ offset: 470, view: 500, content: 1000 })).toBe(true);
  expect(atEnd({ offset: 300, view: 500, content: 1000 })).toBe(false);
});
