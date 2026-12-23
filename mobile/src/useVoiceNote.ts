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

/** `review`: stopped and not sent, waiting for the person's Send or Discard. */
export type NoteState = 'idle' | 'asking' | 'recording' | 'review' | 'sending';

/** Recording mode is only needed while recording; leaving it on keeps the OS audio session in record mode. */
const leaveRecordingMode = () => { setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => {}); };

/** Record a voice note (AAC in MP4), stopping itself at the server's limit, and hand it to `send` with its
 * client-measured length. Backgrounding the app or leaving the screen discards a recording, the latter after a question: nothing is sent
 * that was not stopped on purpose (or run out the clock). Once the person was asked whether to throw it away, only their
 * Send sends it. */
export function useVoiceNote(send: (clip: Blob, durationMs: number, secret: boolean) => Promise<void>) {
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const [state, setState] = useState<NoteState>('idle');
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  // Refs, not state: a second tap lands before React has re-rendered.
  const phase = useRef<NoteState>('idle');
  const startedAt = useRef(0);
  const secret = useRef(false);
  /** The recording as it was stopped. */
  const take = useRef<{ uri: Promise<string | null>; durationMs: number } | null>(null);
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
    if (phase.current === 'review') move('idle');
    if (phase.current === 'recording' || phase.current === 'asking') {
      recorder.stop().catch(() => {});
      leaveRecordingMode();
      move('idle');
    }
  }, [recorder, move]);

  /** Ends the recording and keeps it. */
  const finish = useCallback(() => {
    generation.current += 1;
    take.current = {
      durationMs: clampDuration(Date.now() - startedAt.current),
      uri: recorder.stop().then(() => recorder.uri).finally(leaveRecordingMode),
    };
    // Whoever sends it is told.
    take.current.uri.catch(() => {});
  }, [recorder]);

  const hold = useCallback(() => {
    if (phase.current !== 'recording') return;
    finish();
    move('review');
  }, [finish, move]);

  useUnsent(state === 'recording' || state === 'review', { drop: discard, hold });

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

  const upload = useCallback(() => {
    const { uri, durationMs } = take.current!;
    const mine = ++generation.current;
    setError(null);
    move('sending');
    let clip: Blob | null = null;
    (async () => {
      const at = await uri;
      if (!at) throw new Error('nothing was recorded');
      clip = await (await fetch(at)).blob();
      await sendRef.current(clip, durationMs, secret.current);
    })().then(() => { if (generation.current === mine) move('idle'); }, (e) => {
      if (generation.current !== mine) return;
      setError(e instanceof Error ? e.message : 'could not send the voice note');
      // There is something to try again with.
      move(clip ? 'review' : 'idle');
    });
  }, [move]);

  const stop = useCallback(() => {
    if (phase.current !== 'recording') return;
    finish();
    upload();
  }, [finish, upload]);

  /** Sends the one in review. */
  const sendTake = useCallback((asSecret: boolean) => {
    if (phase.current !== 'review') return;
    secret.current = asSecret;
    upload();
  }, [upload]);

  // The clock, and the limit: at 120 s the note is sent as it stands.
  useEffect(() => {
    if (state !== 'recording') return;
    const timer = setInterval(() => {
      const ms = Date.now() - startedAt.current;
      setElapsed(ms);
      if (ms >= MAX_NOTE_MS) stop();
    }, 250);
    return () => clearInterval(timer);
  }, [state, stop]);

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

  return { state, elapsed, error, start, stop, send: sendTake, discard };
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
