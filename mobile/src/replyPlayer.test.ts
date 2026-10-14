import { CUE_PAUSE_MS, initialPlayer, playerReducer, utteranceFor, type PlayerState } from './replyPlayer';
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

describe('utteranceFor', () => {
  it('speaks prose, and a cue for blocks', () => {
    expect(utteranceFor({ kind: 'speak', text: 'Hi.' })).toBe('Hi.');
    expect(utteranceFor({ kind: 'code', n: 2, lang: 'py', text: 'x' })).toBe('See code block 2');
    expect(utteranceFor({ kind: 'table', n: 1, text: 'x' })).toBe('See table 1');
    expect(CUE_PAUSE_MS).toBe(600);
  });
});
