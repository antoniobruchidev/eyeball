export const MAX_RECORDING_MS = 5 * 60 * 1000;

export type VoiceState =
  | { kind: 'idle' }
  | { kind: 'asking'; target: string }
  | { kind: 'recording'; target: string; startedAt: number; now: number }
  | { kind: 'sending'; target: string }
  | { kind: 'done'; message: string }
  | { kind: 'error'; message: string };

export type VoiceEvent =
  | { type: 'tap'; now: number; sessionId: string }
  | { type: 'granted'; now: number }
  | { type: 'denied' }
  | { type: 'tick'; now: number }
  | { type: 'sent'; text: string; injected: boolean }
  | { type: 'failed'; message: string; transcript: string | null }
  | { type: 'background' }
  | { type: 'unmount' }
  | { type: 'cancelled' }
  | { type: 'clear' };

export const initialVoice: VoiceState = { kind: 'idle' };

/** The mic's whole life as data, so the component only performs effects. */
export function voiceReducer(state: VoiceState, event: VoiceEvent): VoiceState {
  switch (event.type) {
    case 'tap':
      if (state.kind === 'recording') return { kind: 'sending', target: state.target };
      if (state.kind === 'asking' || state.kind === 'sending') return state;
      return { kind: 'asking', target: event.sessionId };
    case 'granted':
      return state.kind === 'asking'
        ? { kind: 'recording', target: state.target, startedAt: event.now, now: event.now }
        : state;
    case 'denied':
      return { kind: 'error', message: 'microphone permission was refused' };
    case 'tick':
      if (state.kind !== 'recording') return state;
      return event.now - state.startedAt >= MAX_RECORDING_MS
        ? { kind: 'sending', target: state.target }
        : { ...state, now: event.now };
    case 'sent':
      return { kind: 'done', message: event.injected ? `sent: ${event.text}` : 'nothing heard' };
    case 'failed':
      return { kind: 'error', message: event.transcript ? `${event.message} — you said: ${event.transcript}` : event.message };
    case 'background':
      // Not while asking: Android reports 'background' while its own
      // permission dialog is up, and that dialog is the thing being awaited.
      return state.kind === 'recording' ? { kind: 'idle' } : state;
    case 'unmount':
      return state.kind === 'recording' || state.kind === 'asking' ? { kind: 'idle' } : state;
    case 'cancelled':
      return state.kind === 'asking' ? { kind: 'idle' } : state;
    case 'clear':
      return { kind: 'idle' };
  }
}
