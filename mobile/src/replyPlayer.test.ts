import { chunkUtterance, CUE_PAUSE_MS, initialPlayer, playerReducer, speakKey, utteranceFor, type PlayerState } from './replyPlayer';
import type { Reply } from './api';

const reply = (id: string, kinds: ('speak' | 'code' | 'table')[]): Reply => ({
  id, created_at: '', markdown: '',
  segments: kinds.map((k, i) => (k === 'speak' ? { kind: 'speak', text: `s${i}` }
    : k === 'code' ? { kind: 'code', n: i, lang: '', text: `c${i}` } : { kind: 'table', n: i, text: `t${i}` })),
});
const run = (s: PlayerState, ...events: Parameters<typeof playerReducer>[1][]) => events.reduce(playerReducer, s);
const IDLE = expect.objectContaining({ phase: 'idle', reply: null, index: 0, queue: [] });

describe('playerReducer', () => {
  it('autoplays a reply: speak, cue, wait, continue, speak, done', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'code', 'speak']), autoplay: true });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'speaking', index: 1 });   // the cue for code block
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'waiting', index: 1 });
    s = run(s, { type: 'continue' });
    expect(s).toMatchObject({ phase: 'speaking', index: 2 });
    s = run(s, { type: 'utteranceDone' });
    expect(s).toEqual(IDLE);
  });

  it('holds a reply as ready when the speaker is off, then plays on tap', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: false });
    expect(s).toMatchObject({ phase: 'ready', index: 0 });
    s = run(s, { type: 'play' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
  });

  it('a reply that is only a code block stops at it and finishes after continue', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    s = run(s, { type: 'utteranceDone' }, { type: 'continue' });
    expect(s).toEqual(IDLE);
  });

  it('an empty reply finishes at once', () => {
    expect(run(initialPlayer, { type: 'arrived', reply: reply('a', []), autoplay: true })).toEqual(IDLE);
  });

  it('queues a second reply and plays it after the first', () => {
    let s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true });
    expect(s.reply?.id).toBe('a');
    expect(s.queue.map((q) => q.reply.id)).toEqual(['b']);
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    expect(s.reply?.id).toBe('b');
  });

  it('skip moves on, replay restarts, close and background end the reply', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'speak', 'speak']), autoplay: true });
    s = run(s, { type: 'skip' });
    expect(s.index).toBe(1);
    s = run(s, { type: 'replay' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    expect(run(s, { type: 'close' })).toEqual(IDLE);
    expect(run(s, { type: 'background' })).toEqual(IDLE);
  });

  it('close plays the next queued reply', () => {
    const s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: false },
      { type: 'close' });
    expect(s).toMatchObject({ phase: 'ready' });
    expect(s.reply?.id).toBe('b');
  });

  it('background drops the queue too: nothing speaks when the app comes back', () => {
    const s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true },
      { type: 'background' });
    expect(s).toEqual(IDLE);
  });

  it('replay at the first segment bumps the turn so speech restarts; a queued arrival does not', () => {
    const s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: true });
    expect(run(s, { type: 'replay' }).turn).toBe(s.turn + 1);
    expect(run(s, { type: 'arrived', reply: reply('b', ['speak']), autoplay: true }).turn).toBe(s.turn);
  });

  it('ignores continue while speaking and utteranceDone while waiting', () => {
    const speaking = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: true });
    expect(playerReducer(speaking, { type: 'continue' })).toBe(speaking);
    const waiting = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true }, { type: 'utteranceDone' });
    expect(playerReducer(waiting, { type: 'utteranceDone' })).toBe(waiting);
  });
});

describe('micOpened', () => {
  const arrive = (id: string, autoplay = true) => ({ type: 'arrived' as const, reply: reply(id, ['speak']), autoplay });
  it('ends the speaking reply and surfaces the next queued one as a chip', () => {
    const s = run(initialPlayer, arrive('a'), arrive('b'), arrive('c'), { type: 'micOpened' });
    expect(s).toMatchObject({ phase: 'ready', reply: { id: 'b' } });
    expect(s.queue.map((q) => [q.reply.id, q.autoplay])).toEqual([['c', false]]);
  });
  it('demotes the queue behind a waiting block too', () => {
    const s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['code']), autoplay: true }, { type: 'utteranceDone' },
      arrive('b'), { type: 'micOpened' });
    expect(s).toMatchObject({ phase: 'ready', reply: { id: 'b' } });
  });
  it('only demotes the queue when a chip is already showing', () => {
    const s = run(initialPlayer, arrive('a', false), arrive('b'), { type: 'micOpened' });
    expect(s).toMatchObject({ phase: 'ready', reply: { id: 'a' } });
    expect(s.queue.map((q) => q.autoplay)).toEqual([false]);
  });
  it('stays idle when nothing is playing', () => {
    expect(run(initialPlayer, { type: 'micOpened' })).toBe(initialPlayer);
  });
});

describe('speakKey', () => {
  it('changes whenever speaking starts, restarts or ends, so cleanup always runs', () => {
    const speaking = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: true });
    const closed = run(speaking, { type: 'close' });
    expect(closed.turn).toBe(speaking.turn);            // the old key alone would not change
    expect(speakKey(closed)).not.toBe(speakKey(speaking));
    expect(speakKey(speaking)).toBe(speaking.turn);
    expect(speakKey(run(speaking, { type: 'replay' }))).not.toBe(speakKey(speaking));
  });
  it('is -1 off the speaking phase', () => {
    const ready = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: false });
    expect(speakKey(ready)).toBe(-1);
  });
});

describe('utteranceFor', () => {
  it('speaks prose, and a cue for blocks', () => {
    expect(utteranceFor({ kind: 'speak', text: 'Hi.' })).toBe('Hi.');
    expect(utteranceFor({ kind: 'code', n: 2, lang: 'py', text: 'x' })).toBe('See code block 2');
    expect(utteranceFor({ kind: 'table', n: 1, text: 'x' })).toBe('See table 1');
    expect(CUE_PAUSE_MS).toBe(600);
  });
});

describe('muted', () => {
  it('turns the speaking reply into the chip and demotes the queue', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'speak']), autoplay: true });
    s = run(s, { type: 'utteranceDone' },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('c', ['speak']), autoplay: true });
    s = run(s, { type: 'muted' });
    expect(s).toMatchObject({ phase: 'ready', index: 0 });
    expect(s.reply?.id).toBe('a');
    expect(s.queue.map((q) => q.autoplay)).toEqual([false, false]);
    expect(speakKey(s)).toBe(-1);
  });

  it('turns a waiting reply into the chip', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true }, { type: 'utteranceDone' });
    expect(s.phase).toBe('waiting');
    expect(run(s, { type: 'muted' })).toMatchObject({ phase: 'ready', index: 0 });
  });

  it('leaves idle alone and keeps a ready chip while demoting its queue', () => {
    expect(run(initialPlayer, { type: 'muted' })).toEqual(initialPlayer);
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: false },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true });
    s = run(s, { type: 'muted' });
    expect(s.phase).toBe('ready');
    expect(s.queue[0].autoplay).toBe(false);
  });
});

describe('resume', () => {
  it('re-speaks the current segment by bumping turn', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'speak']), autoplay: true }, { type: 'utteranceDone' });
    const after = run(s, { type: 'resume' });
    expect(after).toMatchObject({ phase: 'speaking', index: 1, turn: s.turn + 1 });
  });

  it('does nothing outside speaking', () => {
    const ready = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: false });
    expect(run(ready, { type: 'resume' })).toEqual(ready);
    expect(run(initialPlayer, { type: 'resume' })).toEqual(initialPlayer);
    const waiting = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true }, { type: 'utteranceDone' });
    expect(run(waiting, { type: 'resume' })).toEqual(waiting);
  });
});

describe('chunkUtterance', () => {
  it('returns short text whole', () => {
    expect(chunkUtterance('Hello there.', 100)).toEqual(['Hello there.']);
  });

  it('cuts at sentence ends within the limit and keeps every word', () => {
    const text = 'One sentence here. Another sentence here! A third one? Fourth sentence here.';
    const chunks = chunkUtterance(text, 40);
    expect(chunks.every((c) => c.length <= 40)).toBe(true);
    expect(chunks.join(' ')).toBe(text);
    expect(chunks[0]).toBe('One sentence here.');
  });

  it('hard-cuts a long sentence at a space, and a spaceless run at the limit', () => {
    const words = Array(50).fill('word').join(' ');
    const chunks = chunkUtterance(words, 30);
    expect(chunks.every((c) => c.length <= 30)).toBe(true);
    expect(chunks.join(' ')).toBe(words);
    const run = 'x'.repeat(95);
    const hard = chunkUtterance(run, 40);
    expect(hard.every((c) => c.length <= 40)).toBe(true);
    expect(hard.join('')).toBe(run);
  });
});
