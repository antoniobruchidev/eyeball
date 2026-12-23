import {
  AudioModule, RecordingPresets, setAudioModeAsync, useAudioPlayer, useAudioPlayerStatus, useAudioRecorder,
  type AudioSource,
} from 'expo-audio';
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { setRecording } from './micState';
import { clampDuration, MAX_NOTE_MS } from './room';
import { startRecording } from './startRecording';
import { useUnsent } from './unsent';

export type NoteState = 'idle' | 'asking' | 'recording' | 'sending';

/** Recording mode is only needed while recording; leaving it on keeps the OS audio session in record mode. */
const leaveRecordingMode = () => { setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {}); };

/** Record a voice note (AAC in MP4), stopping itself at the server's limit, and hand it to `send` with its
 * client-measured length. Backgrounding the app or leaving the screen discards a recording, the latter after a question: nothing is sent
 * that was not stopped on purpose (or run out the clock). */
export function useVoiceNote(send: (clip: Blob, durationMs: number, secret: boolean) => Promise<void>) {
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const [state, setState] = useState<NoteState>('idle');
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  // Refs, not state: a second tap lands before React has re-rendered.
  const phase = useRef<NoteState>('idle');
  const startedAt = useRef(0);
  const secret = useRef(false);
  const generation = useRef(0);
  const sendRef = useRef(send);
  sendRef.current = send;

  const move = useCallback((next: NoteState) => {
    phase.current = next;
    setState(next);
    setRecording(next === 'asking' || next === 'recording');
  }, []);

  const discard = useCallback(() => {
    generation.current += 1;
    if (phase.current === 'recording' || phase.current === 'asking') {
      recorder.stop().catch(() => {});
      leaveRecordingMode();
      move('idle');
    }
  }, [recorder, move]);

  const maySend = useUnsent(state === 'recording', discard);

  const start = useCallback((asSecret: boolean) => {
    if (phase.current !== 'idle') return;
    setError(null);
    secret.current = asSecret;
    move('asking');
    const mine = ++generation.current;
    startRecording({
      requestPermission: async () => (await AudioModule.requestRecordingPermissionsAsync()).granted,
      setMode: () => setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true }),
      prepare: () => recorder.prepareToRecordAsync(),
      record: () => recorder.record(),
      stop: () => recorder.stop(),
      isBackground: () => AppState.currentState === 'background',
    }, () => generation.current !== mine).then((result) => {
      if (generation.current !== mine) return;
      if (result === 'recording') {
        startedAt.current = Date.now();
        setElapsed(0);
        move('recording');
        return;
      }
      leaveRecordingMode();
      if (result === 'denied') setError('microphone permission was refused');
      move('idle');
    }).catch(() => {
      if (generation.current !== mine) return;
      leaveRecordingMode();
      setError('could not start recording');
      move('idle');
    });
  }, [recorder, move]);

  const stop = useCallback(() => {
    if (phase.current !== 'recording' || !maySend()) return;
    const durationMs = clampDuration(Date.now() - startedAt.current);
    const mine = ++generation.current;
    move('sending');
    (async () => {
      await recorder.stop();
      leaveRecordingMode();
      const uri = recorder.uri;
      if (!uri) throw new Error('nothing was recorded');
      const clip = await (await fetch(uri)).blob();
      await sendRef.current(clip, durationMs, secret.current);
    })().catch((e) => {
      leaveRecordingMode();
      if (generation.current === mine) setError(e instanceof Error ? e.message : 'could not send the voice note');
    }).finally(() => {
      if (generation.current === mine) move('idle');
    });
  }, [recorder, move, maySend]);

  // The clock, and the limit: at 120 s the note is sent as it stands, or, while the person is asked whether to throw it
  // away, waits for the answer.
  useEffect(() => {
    if (state !== 'recording') return;
    let full = false;
    const timer = setInterval(() => {
      const ms = Math.min(Date.now() - startedAt.current, MAX_NOTE_MS);
      setElapsed(ms);
      if (ms < MAX_NOTE_MS) return;
      if (!full && !maySend()) recorder.pause();
      full = true;
      stop();
    }, 250);
    return () => clearInterval(timer);
  }, [state, stop, maySend, recorder]);

  useEffect(() => {
    // Android reports 'background' while its permission dialog is up, so only a recording is discarded here.
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background' && phase.current === 'recording') discard();
    });
    return () => {
      sub.remove();
      discard();
      setRecording(false);
    };
  }, [discard]);

  return { state, elapsed, error, start, stop };
}

/** One player for the whole screen: a tap on a note plays it (replacing any other), a second tap pauses.
 * The phone is held awake while a note plays, as it is while a reply is read aloud. */
export function useNotePlayer(sourceOf: (id: number) => AudioSource) {
  const player = useAudioPlayer(null);
  const status = useAudioPlayerStatus(player);
  const [current, setCurrent] = useState<number | null>(null);
  const playing = current !== null && status.playing;

  const toggle = useCallback((id: number) => {
    if (current === id) {
      if (player.playing) player.pause(); else player.play();
      return;
    }
    setCurrent(id);
    setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {});
    player.replace(sourceOf(id));
    player.play();
  }, [current, player, sourceOf]);

  useEffect(() => {
    if (status.didJustFinish) setCurrent(null);
  }, [status.didJustFinish]);

  useEffect(() => {
    if (!playing) return;
    activateKeepAwakeAsync('room-note').catch(() => {});
    return () => { deactivateKeepAwake('room-note').catch(() => {}); };
  }, [playing]);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background') { try { player.pause(); } catch { /* released */ } }
    });
    return () => sub.remove();
  }, [player]);

  return { current, playing, toggle };
}
