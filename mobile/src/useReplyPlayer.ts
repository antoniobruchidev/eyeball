import { setAudioModeAsync } from 'expo-audio';
import * as Speech from 'expo-speech';
import { useEffect, useReducer, useRef, type Dispatch } from 'react';
import { AppState } from 'react-native';
import { isRecording, subscribeRecording } from './micState';
import { pickVoiceLanguage } from './speechVoice';
import {
  chunkUtterance, CUE_PAUSE_MS, initialPlayer, isBlock, playerReducer, speakKey, utteranceFor,
  type PlayerEvent, type PlayerState,
} from './replyPlayer';

const stopSpeech = () => { Speech.stop().catch(() => {}); };

/** The device's voices, asked for once per app run. A failure counts as none. */
let voicesOnce: Promise<{ language: string }[]> | undefined;
const availableVoices = () => {
  voicesOnce ??= Speech.getAvailableVoicesAsync().catch(() => []);
  return voicesOnce;
};

/** The player plus the last reply heard to its end (`seq` counts them, so the same reply finishing twice is told twice). */
interface Tracked { player: PlayerState; finished: { id: string; seq: number } | null }

/** Whether `event` takes `s` past its reply's last segment: the last
 * utterance ending, or Continue (or Skip) past a last block whose cue was
 * read. A reply cut short by the mic, the background, mute, Close or a
 * speech error is not. */
function passesEnd(s: PlayerState, event: PlayerEvent): boolean {
  if (!s.reply || s.index !== s.reply.segments.length - 1) return false;
  const last = s.reply.segments[s.index];
  if (event.type === 'utteranceDone') return s.phase === 'speaking' && !isBlock(last);
  if (event.type === 'continue' || event.type === 'skip') return s.phase === 'waiting';
  return false;
}

/** Speech that failed moves playback on like a finished utterance, but
 * nothing it ends counts as heard. Internal to the hook. */
type TrackedEvent = PlayerEvent | { type: 'utteranceFailed' };

function tracked(t: Tracked, event: TrackedEvent): Tracked {
  const failed = event.type === 'utteranceFailed';
  const step: PlayerEvent = failed ? { type: 'utteranceDone' } : event;
  const player = playerReducer(t.player, step);
  if (failed || !passesEnd(t.player, step)) return player === t.player ? t : { ...t, player };
  return { player, finished: { id: t.player.reply!.id, seq: (t.finished?.seq ?? 0) + 1 } };
}

/** Speaks replies through `playerReducer`. Speech never outlives the screen
 * using it, the foreground or an open microphone; turning `speakerOn` off
 * silences it at once. `onFinished` hears each reply played to its end. */
export function useReplyPlayer(
  speakerOn: boolean,
  onFinished: (replyId: string) => void,
): { state: PlayerState; dispatch: Dispatch<PlayerEvent> } {
  const [{ player: state, finished }, dispatch] = useReducer(tracked, { player: initialPlayer, finished: null });
  const phase = useRef(state.phase);
  phase.current = state.phase;
  const finishedRef = useRef(onFinished);
  finishedRef.current = onFinished;

  useEffect(() => {
    if (finished) finishedRef.current(finished.id);
  }, [finished]);

  // Opening the microphone ends playback: the phone would otherwise record
  // Claude's own spoken reply and send it back as the next prompt.
  // When it closes under a reply that should be speaking, say it again.
  useEffect(() => subscribeRecording((on) => {
    if (on) {
      stopSpeech();
      dispatch({ type: 'micOpened' });
    } else if (phase.current === 'speaking') {
      dispatch({ type: 'resume' });
    }
  }), []);

  // 🔇 silences at once: what is playing becomes the chip and nothing queued
  // starts on its own.
  useEffect(() => {
    if (speakerOn) return;
    stopSpeech();
    dispatch({ type: 'muted' });
  }, [speakerOn]);

  // Speak whatever segment the state machine says is current.
  const seg = state.reply && state.phase === 'speaking' ? state.reply.segments[state.index] : null;
  const key = speakKey(state);
  useEffect(() => {
    if (!seg) return;
    let cancelled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const block = isBlock(seg);
    const done = () => { if (!cancelled) dispatch({ type: 'utteranceDone' }); };
    const failed = () => { if (!cancelled) dispatch({ type: 'utteranceFailed' }); };
    const say = async () => {
      if (cancelled || isRecording()) return;
      // Only playsInSilentMode: this call resets every field it omits, and
      // the mic's own recording mode must not be touched. Awaited, because
      // leaving the recording mode resets it and speech must not race that.
      await setAudioModeAsync({ playsInSilentMode: true }).catch(() => {});
      if (cancelled || isRecording()) return;
      // A speak segment in another language gets a voice for it; code and
      // table cues are spoken in the default voice.
      const voice = seg.kind === 'speak' ? pickVoiceLanguage(seg.language, await availableVoices()) : undefined;
      if (cancelled || isRecording()) return;
      const options = voice ? { language: voice } : {};
      // Android drops input over its limit without any callback, so a long
      // utterance is spoken as sentence-sized chunks, one after another.
      const chunks = chunkUtterance(utteranceFor(seg), Speech.maxSpeechInputLength || 1500);
      const speakChunk = (i: number) => {
        if (cancelled) return;
        if (i >= chunks.length) {
          if (block) timers.push(setTimeout(done, CUE_PAUSE_MS));
          else done();
          return;
        }
        Speech.speak(chunks[i], { ...options, onDone: () => speakChunk(i + 1), onError: failed });
      };
      speakChunk(0);
    };
    if (block) timers.push(setTimeout(() => { void say(); }, CUE_PAUSE_MS));
    else void say();
    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
      stopSpeech();
    };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps -- `key` is the start/restart/end signal

  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background') {
        stopSpeech();
        dispatch({ type: 'background' });
      }
    });
    return () => {
      sub.remove();
      stopSpeech();
    };
  }, []);

  return { state, dispatch };
}
