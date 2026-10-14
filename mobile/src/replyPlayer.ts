import type { Reply, ReplySegment } from './api';

export const CUE_PAUSE_MS = 600;

export type Phase = 'idle' | 'ready' | 'speaking' | 'waiting';

export interface PlayerState {
  phase: Phase;
  reply: Reply | null;
  index: number;
  queue: { reply: Reply; autoplay: boolean }[];
  /** Bumped every time an utterance should (re)start — the sheet's speech
   * effect keys on it, so Replay at index 0 restarts and a queued arrival
   * mid-sentence does not. Never reset: it only grows. */
  turn: number;
}

export type PlayerEvent =
  | { type: 'arrived'; reply: Reply; autoplay: boolean }
  | { type: 'play' }
  | { type: 'utteranceDone' }
  | { type: 'continue' }
  | { type: 'skip' }
  | { type: 'replay' }
  | { type: 'close' }
  | { type: 'micOpened' }
  | { type: 'muted' }
  | { type: 'resume' }
  | { type: 'background' };

export const initialPlayer: PlayerState = { phase: 'idle', reply: null, index: 0, queue: [], turn: 0 };

/** Pieces of at most `max` characters, cut at sentence ends (at a space when
 * one sentence is longer, mid-word only for a spaceless run). Android's
 * TextToSpeech rejects longer input silently, so the sheet speaks these in turn. */
export function chunkUtterance(text: string, max: number): string[] {
  const chunks: string[] = [];
  let current = '';
  for (let sentence of text.split(/(?<=[.!?]) /)) {
    while (sentence.length > max) {
      const space = sentence.lastIndexOf(' ', max);
      const cut = space > 0 ? space : max;
      if (current) { chunks.push(current); current = ''; }
      chunks.push(sentence.slice(0, cut));
      sentence = sentence.slice(cut).replace(/^ /, '');
    }
    if (!sentence) continue;
    if (current && current.length + 1 + sentence.length > max) {
      chunks.push(current);
      current = sentence;
    } else {
      current = current ? `${current} ${sentence}` : sentence;
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

export const isBlock = (s: ReplySegment) => s.kind !== 'speak';

export function utteranceFor(s: ReplySegment): string {
  if (s.kind === 'speak') return s.text;
  return s.kind === 'code' ? `See code block ${s.n}` : `See table ${s.n}`;
}

function begin(reply: Reply, autoplay: boolean, queue: PlayerState['queue'], turn: number): PlayerState {
  if (reply.segments.length === 0) return next({ ...initialPlayer, queue, turn });
  return { phase: autoplay ? 'speaking' : 'ready', reply, index: 0, queue, turn: turn + 1 };
}

/** The current reply is over: play the next queued one, or go idle. */
function next(state: PlayerState): PlayerState {
  const [head, ...rest] = state.queue;
  return head ? begin(head.reply, head.autoplay, rest, state.turn) : { ...initialPlayer, turn: state.turn };
}

function advance(state: PlayerState): PlayerState {
  const index = state.index + 1;
  if (!state.reply || index >= state.reply.segments.length) return next(state);
  return { ...state, phase: 'speaking', index, turn: state.turn + 1 };
}

/** The speech effect's dependency: it changes whenever speaking starts,
 * restarts or ends (turn alone does not change when the last reply closes). */
export const speakKey = (s: PlayerState): number => (s.phase === 'speaking' ? s.turn : -1);

/** A reply's whole playback as data; the sheet only performs speech and timers. */
export function playerReducer(state: PlayerState, event: PlayerEvent): PlayerState {
  switch (event.type) {
    case 'arrived':
      if (state.phase === 'idle') return begin(event.reply, event.autoplay, state.queue, state.turn);
      return { ...state, queue: [...state.queue, { reply: event.reply, autoplay: event.autoplay }] };
    case 'play':
      return state.phase === 'ready' ? { ...state, phase: 'speaking', index: 0, turn: state.turn + 1 } : state;
    case 'utteranceDone': {
      if (state.phase !== 'speaking' || !state.reply) return state;
      const seg = state.reply.segments[state.index];
      return isBlock(seg) ? { ...state, phase: 'waiting' } : advance(state);
    }
    case 'continue':
      return state.phase === 'waiting' ? advance(state) : state;
    case 'skip':
      return state.phase === 'speaking' || state.phase === 'waiting' ? advance(state) : state;
    case 'replay':
      return state.reply ? { ...state, phase: 'speaking', index: 0, turn: state.turn + 1 } : state;
    case 'close':
      return state.reply ? next(state) : state;
    case 'micOpened': {
      // Never speak into an open mic: end what is playing and demote the
      // queue so the next reply waits behind a chip instead of being lost.
      if (state.phase === 'idle') return state;
      const queue = state.queue.map((q) => ({ ...q, autoplay: false }));
      const demoted = { ...state, queue };
      return state.phase === 'ready' ? demoted : next(demoted);
    }
    case 'muted': {
      // 🔇 means nothing is spoken: what is playing becomes the chip and
      // nothing queued starts by itself.
      if (state.phase === 'idle') return state;
      const queue = state.queue.map((q) => ({ ...q, autoplay: false }));
      return { ...state, phase: 'ready', index: 0, queue };
    }
    case 'resume':
      // The mic closed under a reply that should be speaking: say the
      // current segment again.
      return state.phase === 'speaking' ? { ...state, turn: state.turn + 1 } : state;
    case 'background':
      // Leaving the app drops everything queued: nothing should start
      // talking the moment the owner comes back.
      return { ...initialPlayer, turn: state.turn };
  }
}
