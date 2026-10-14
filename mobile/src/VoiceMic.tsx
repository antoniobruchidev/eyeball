import { AudioModule, RecordingPresets, setAudioModeAsync, useAudioRecorder } from 'expo-audio';
import { useEffect, useReducer, useRef } from 'react';
import { AppState, Pressable, StyleSheet, Text, View } from 'react-native';
import { sendVoiceClip, VoiceUploadError } from './api';
import { setRecording } from './micState';
import { startRecording } from './startRecording';
import { useColors } from './theme';
import type { Connection } from './types';
import { initialVoice, voiceReducer } from './voiceState';

/** Tap to record, tap to send to the session on screen. Background or
 * leaving the screen discards the recording: nothing is ever sent that
 * the owner did not tap to send. */
/** Recording mode is only needed while recording; leaving it on keeps the
 * OS audio session in record mode. */
const leaveRecordingMode = () => { setAudioModeAsync({ allowsRecording: false }).catch(() => {}); };

export function VoiceMic({ conn, sessionId }: { conn: Connection; sessionId: string }) {
  const colors = useColors();
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const [state, dispatch] = useReducer(voiceReducer, initialVoice);
  const prev = useRef(state.kind);
  const generation = useRef(0);

  // Effects follow state transitions.
  useEffect(() => {
    const was = prev.current;
    prev.current = state.kind;
    if (was === 'asking' && state.kind !== 'asking') generation.current += 1;
    if (state.kind === 'asking' && was !== 'asking') {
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
          // Cancelled for the app being in the background: nothing else
          // moved the state on. A newer start owns it if the generation moved.
          else if (generation.current === mine) dispatch({ type: 'cancelled' });
        }
      }).catch(() => {
        leaveRecordingMode();
        dispatch({ type: 'failed', message: 'could not start recording', transcript: null });
      });
    }
    if (state.kind === 'sending' && was === 'recording') {
      const target = state.target;
      (async () => {
        await recorder.stop();
        leaveRecordingMode();
        const uri = recorder.uri;
        if (!uri) throw new VoiceUploadError('nothing was recorded', null);
        const clip = await (await fetch(uri)).blob();
        const result = await sendVoiceClip(conn, target, clip);
        dispatch({ type: 'sent', text: result.text, injected: result.injected });
      })().catch((e) => dispatch({
        type: 'failed',
        message: e instanceof Error ? e.message : 'voice input failed',
        transcript: e instanceof VoiceUploadError ? e.transcript : null,
      }));
    }
    if (state.kind === 'idle' && was === 'recording') {
      // Discarded (background or unmount): stop without sending.
      recorder.stop().catch(() => {});
      leaveRecordingMode();
    }
  }, [state, recorder, conn]);

  // Tell the reply sheet the microphone is (about to be) open.
  useEffect(() => {
    setRecording(state.kind === 'asking' || state.kind === 'recording');
  }, [state.kind]);
  useEffect(() => () => setRecording(false), []);

  useEffect(() => {
    if (state.kind !== 'recording') return;
    const timer = setInterval(() => dispatch({ type: 'tick', now: Date.now() }), 250);
    return () => clearInterval(timer);
  }, [state.kind]);

  useEffect(() => {
    if (state.kind !== 'done') return;
    const timer = setTimeout(() => dispatch({ type: 'clear' }), 4000);
    return () => clearTimeout(timer);
  }, [state.kind]);

  useEffect(() => {
    // Only a recording is discarded here. An 'asking' mic must survive:
    // Android reports 'background' while its permission dialog is up.
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background') dispatch({ type: 'background' });
    });
    return () => {
      sub.remove();
      generation.current += 1;
      dispatch({ type: 'unmount' });
      recorder.stop().catch(() => {});
      leaveRecordingMode();
    };
  }, [recorder]);

  const recording = state.kind === 'recording';
  const seconds = recording ? Math.floor((state.now - state.startedAt) / 1000) : 0;
  return (
    <View style={styles.row}>
      <Pressable
        onPress={() => dispatch({ type: 'tap', now: Date.now(), sessionId })}
        disabled={state.kind === 'asking' || state.kind === 'sending'}
        accessibilityRole="button"
        accessibilityLabel={recording ? 'stop recording and send' : 'record a voice message'}
        style={[styles.mic, { backgroundColor: recording ? colors.fail : colors.card, borderColor: colors.border }]}
      >
        <Text style={{ color: recording ? '#fff' : colors.text, fontSize: 18 }}>
          {recording ? `■ ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
            : state.kind === 'sending' || state.kind === 'asking' ? '…' : '🎤'}
        </Text>
      </Pressable>
      {(state.kind === 'done' || state.kind === 'error') && (
        <Text accessibilityLiveRegion="polite" numberOfLines={3}
          style={[styles.status, { color: state.kind === 'error' ? colors.fail : colors.muted }]}>
          {state.message}
        </Text>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12 },
  mic: { minWidth: 64, minHeight: 48, borderRadius: 24, borderWidth: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 16 },
  status: { flex: 1, fontSize: 13 },
});
