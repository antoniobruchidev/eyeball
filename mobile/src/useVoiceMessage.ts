import {
  AudioModule, RecordingPresets, setAudioModeAsync, useAudioPlayer, useAudioPlayerStatus, useAudioRecorder,
} from 'expo-audio';
import { useCallback, useEffect, useReducer, useRef } from 'react';
import { AppState } from 'react-native';
import { isApiError } from './api';
import { voiceRefusal } from './chat';
import { setRecording } from './micState';
import { startRecording } from './startRecording';
import { useUnsent } from './unsent';
import { initialVoice, voiceReducer, type VoiceTarget } from './voiceState';

const DONE_SHOWN_MS = 4000;
const ERROR_SHOWN_MS = 8000;

/** Recording mode is only needed while recording; leaving it on keeps the OS audio session in record mode. */
const leaveRecordingMode = () => { setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {}); };

/** Record a message for a Claude session, listen back, then Send or Discard it. Nothing is uploaded
 * before Send; backgrounding the app while recording, or leaving the screen (which asks first), throws the take away. */
export function useVoiceMessage(
  send: (target: VoiceTarget, clip: Blob) => Promise<{ text: string; injected: boolean }>,
  /** The terminal is locked: the take is kept for review, and goes only with a new tap on Send. */
  onLocked: (target: VoiceTarget) => void,
  /** What makes the repo ready for the chat, as `readyText` says it. */
  how: string,
) {
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const player = useAudioPlayer(null);
  const playerStatus = useAudioPlayerStatus(player);
  const [state, dispatch] = useReducer(voiceReducer, initialVoice);
  const prev = useRef(state.kind);
  const generation = useRef(0);
  const sendRef = useRef(send);
  sendRef.current = send;
  const lockedRef = useRef(onLocked);
  lockedRef.current = onLocked;
  const howRef = useRef(how);
  howRef.current = how;

  // Only pause what is playing: on iOS a pause deactivates the shared audio session
  // ~100ms later, which silently cuts off a recording that has just started.
  const stopPlayback = useCallback(() => {
    try { if (player.playing) player.pause(); } catch { /* released */ }
  }, [player]);

  // Effects follow state transitions.
  useEffect(() => {
    const was = prev.current;
    prev.current = state.kind;
    if (was === 'asking' && state.kind !== 'asking') generation.current += 1;
    if (state.kind === 'asking' && was !== 'asking') {
      stopPlayback();
      const mine = ++generation.current;
      startRecording({
        requestPermission: async () => (await AudioModule.requestRecordingPermissionsAsync()).granted,
        setMode: () => setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true }),
        prepare: () => recorder.prepareToRecordAsync(),
        record: () => recorder.record(),
        stop: () => recorder.stop(),
        isBackground: () => AppState.currentState === 'background',
      }, () => generation.current !== mine).then((result) => {
        if (result === 'recording') dispatch({ type: 'granted', now: Date.now() });
        else {
          leaveRecordingMode();
          if (result === 'denied') dispatch({ type: 'denied' });
          // A newer start owns the state if the generation moved.
          else if (generation.current === mine) dispatch({ type: 'cancelled' });
        }
      }).catch(() => {
        leaveRecordingMode();
        dispatch({ type: 'cancelled' });
      });
    }
    if (state.kind === 'stopping' && was === 'recording') {
      recorder.stop()
        .then(() => recorder.uri, () => null)
        .then((uri) => { leaveRecordingMode(); dispatch({ type: 'stopped', uri: uri ?? null }); });
    }
    if (state.kind === 'sending' && was === 'review') {
      stopPlayback();
      const { target, take } = state;
      (async () => {
        const clip = await (await fetch(take.uri)).blob();
        const result = await sendRef.current(target, clip);
        dispatch({ type: 'sent', text: result.text, injected: result.injected });
      })().catch((e) => {
        dispatch({ type: 'failed', ...voiceRefusal(e, howRef.current) });
        if (isApiError(e, 'locked')) lockedRef.current(target);
      });
    }
    if (state.kind === 'idle' && was === 'review') stopPlayback();
    if (state.kind === 'idle' && was === 'recording') {
      // Discarded (background or unmount): stop without keeping the take.
      recorder.stop().catch(() => {});
      leaveRecordingMode();
    }
  }, [state, recorder, stopPlayback]);

  // Tell the reply player the microphone is (about to be) open.
  useEffect(() => {
    setRecording(state.kind === 'asking' || state.kind === 'recording');
  }, [state.kind]);

  useEffect(() => {
    if (state.kind !== 'recording') return;
    const timer = setInterval(() => dispatch({ type: 'tick', now: Date.now() }), 250);
    return () => clearInterval(timer);
  }, [state.kind]);

  useEffect(() => {
    if (state.kind !== 'done' && state.kind !== 'error') return;
    const timer = setTimeout(() => dispatch({ type: 'clear' }), state.kind === 'done' ? DONE_SHOWN_MS : ERROR_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [state.kind]);

  useEffect(() => {
    // Only a recording is discarded here. An 'asking' mic must survive:
    // Android reports 'background' while its permission dialog is up.
    const sub = AppState.addEventListener('change', (s) => {
      if (s !== 'background') return;
      dispatch({ type: 'background' });
      stopPlayback();
    });
    return () => {
      sub.remove();
      generation.current += 1;
      dispatch({ type: 'unmount' });
      recorder.stop().catch(() => {});
      leaveRecordingMode();
      setRecording(false);
    };
  }, [recorder, stopPlayback]);

  const record = useCallback((target: VoiceTarget) => dispatch({ type: 'record', now: Date.now(), target }), []);
  const stop = useCallback(() => dispatch({ type: 'stop', now: Date.now() }), []);
  const sendTake = useCallback(() => dispatch({ type: 'send' }), []);
  const discard = useCallback(() => dispatch({ type: 'discard' }), []);
  /** Throw away a take in progress or under review (its controls left the screen); one being sent goes on. */
  const abandon = useCallback(() => dispatch({ type: 'abandon' }), []);
  // Nothing here is sent by itself, so nothing has to be held while the person is asked.
  useUnsent(state.kind === 'recording' || state.kind === 'stopping' || state.kind === 'review', { drop: abandon });
  const uri = state.kind === 'review' ? state.take.uri : null;
  const replaying = uri !== null && playerStatus.playing;
  const replay = useCallback(() => {
    if (!uri) return;
    if (player.playing) { player.pause(); return; }
    // Playback waits for the session to leave record mode, or iOS routes it to the earpiece.
    setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {}).then(() => {
      player.replace({ uri });
      player.play();
    });
  }, [player, uri]);

  return { state, record, stop, send: sendTake, discard, abandon, replay, replaying };
}
