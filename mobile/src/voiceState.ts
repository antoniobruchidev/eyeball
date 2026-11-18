export const MAX_RECORDING_MS = 5 * 60 * 1000;

/** Which Claude session a message goes to: a session on one server. */
export interface VoiceTarget { server: string; session: string }

/** A finished recording waiting for Replay, Send or Discard. */
export interface Take { uri: string; durationMs: number }

export type VoiceState =
  | { kind: 'idle' }
  | { kind: 'asking'; target: VoiceTarget }
  | { kind: 'recording'; target: VoiceTarget; startedAt: number; now: number }
  | { kind: 'stopping'; target: VoiceTarget; durationMs: number }
  /** `error` is the last send's failure: the take is kept so it can be sent again. */
  | { kind: 'review'; target: VoiceTarget; take: Take; error: string | null }
  | { kind: 'sending'; target: VoiceTarget; take: Take }
  | { kind: 'done'; target: VoiceTarget; message: string }
  | { kind: 'error'; target: VoiceTarget | null; message: string };

export type VoiceEvent =
  | { type: 'record'; now: number; target: VoiceTarget }
  | { type: 'granted'; now: number }
  | { type: 'denied' }
  | { type: 'cancelled' }
  | { type: 'tick'; now: number }
  | { type: 'stop'; now: number }
  | { type: 'stopped'; uri: string | null }
  | { type: 'send' }
  | { type: 'sent'; text: string; injected: boolean }
  | { type: 'failed'; message: string; transcript: string | null }
  | { type: 'discard' }
  | { type: 'background' }
  /** The take's controls left the screen: drop it, unless it is already being sent. */
  | { type: 'abandon' }
  | { type: 'unmount' }
  | { type: 'clear' };

export const initialVoice: VoiceState = { kind: 'idle' };

/** Whether the recorder is free to start a new message. */
export function canRecord(state: VoiceState): boolean {
  return state.kind === 'idle' || state.kind === 'done' || state.kind === 'error';
}

/** The message recorder's whole life as data, so the screen only performs effects.
 * Nothing is ever sent without a tap on Send: stopping (by hand or at the limit)
 * only leads to review, and leaving the app while recording throws the take away. */
export function voiceReducer(state: VoiceState, event: VoiceEvent): VoiceState {
  switch (event.type) {
    case 'record':
      return canRecord(state) ? { kind: 'asking', target: event.target } : state;
    case 'granted':
      return state.kind === 'asking'
        ? { kind: 'recording', target: state.target, startedAt: event.now, now: event.now }
        : state;
    case 'denied':
      return state.kind === 'asking'
        ? { kind: 'error', target: state.target, message: 'microphone permission was refused' }
        : state;
    case 'cancelled':
      return state.kind === 'asking' ? { kind: 'idle' } : state;
    case 'tick':
      if (state.kind !== 'recording') return state;
      return event.now - state.startedAt >= MAX_RECORDING_MS
        ? { kind: 'stopping', target: state.target, durationMs: MAX_RECORDING_MS }
        : { ...state, now: event.now };
    case 'stop':
      return state.kind === 'recording'
        ? { kind: 'stopping', target: state.target, durationMs: Math.min(event.now - state.startedAt, MAX_RECORDING_MS) }
        : state;
    case 'stopped':
      if (state.kind !== 'stopping') return state;
      return event.uri
        ? { kind: 'review', target: state.target, take: { uri: event.uri, durationMs: state.durationMs }, error: null }
        : { kind: 'error', target: state.target, message: 'nothing was recorded' };
    case 'send':
      return state.kind === 'review' ? { kind: 'sending', target: state.target, take: state.take } : state;
    case 'sent':
      if (state.kind !== 'sending') return state;
      return { kind: 'done', target: state.target, message: event.injected ? `sent: ${event.text}` : 'nothing heard' };
    case 'failed':
      if (state.kind !== 'sending') return state;
      return {
        kind: 'review', target: state.target, take: state.take,
        error: event.transcript ? `${event.message} — you said: ${event.transcript}` : event.message,
      };
    case 'discard':
      return state.kind === 'review' ? { kind: 'idle' } : state;
    case 'abandon':
      return state.kind === 'asking' || state.kind === 'recording' || state.kind === 'stopping' || state.kind === 'review'
        ? { kind: 'idle' }
        : state;
    case 'background':
      // Not while asking: Android reports 'background' while its own
      // permission dialog is up, and that dialog is the thing being awaited.
      return state.kind === 'recording' ? { kind: 'idle' } : state;
    case 'unmount':
      return { kind: 'idle' };
    case 'clear':
      return state.kind === 'done' || state.kind === 'error' ? { kind: 'idle' } : state;
  }
}
