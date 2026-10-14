import { setAudioModeAsync } from 'expo-audio';
import * as Clipboard from 'expo-clipboard';
import * as Speech from 'expo-speech';
import { useEffect, useReducer, useRef } from 'react';
import { AppState, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { fetchReply } from './api';
import { isRecording, subscribeRecording } from './micState';
import { CUE_PAUSE_MS, initialPlayer, isBlock, playerReducer, speakKey, utteranceFor } from './replyPlayer';
import type { TerminalStream } from './terminalStream';
import { useColors } from './theme';
import type { Connection } from './types';

const stopSpeech = () => { Speech.stop().catch(() => {}); };

/** Reads Claude's finished replies aloud for the session on screen, stopping
 * at each code block or table until Continue. Speech never outlives the
 * screen, the foreground or an open microphone. */
export function ReplySheet({ conn, sessionId, stream, speakerOn, bottomOffset = 0 }: {
  conn: Connection; sessionId: string; stream: TerminalStream; speakerOn: boolean;
  /** Height of what must stay tappable below the sheet (the mic row). */
  bottomOffset?: number;
}) {
  const colors = useColors();
  const [state, dispatch] = useReducer(playerReducer, initialPlayer);
  const speaker = useRef(speakerOn);
  speaker.current = speakerOn;
  const phase = useRef(state.phase);
  phase.current = state.phase;

  useEffect(() => {
    let alive = true;
    // Runs inside the socket message handler: it must never throw.
    stream.setReplyListener((id) => {
      try {
        const autoplay = speaker.current && !isRecording();
        fetchReply(conn, sessionId, id)
          .then((reply) => { if (alive) dispatch({ type: 'arrived', reply, autoplay }); })
          .catch(() => {});
      } catch {
        // A reply that cannot be fetched is simply not read.
      }
    });
    return () => {
      alive = false;
      stream.setReplyListener(null);
    };
  }, [conn, sessionId, stream]);

  // Opening the microphone ends playback: the phone would otherwise record
  // Claude's own spoken reply and send it back as the next prompt.
  useEffect(() => subscribeRecording((on) => {
    if (!on || (phase.current !== 'speaking' && phase.current !== 'waiting')) return;
    stopSpeech();
    dispatch({ type: 'micOpened' });
  }), []);

  // Speak whatever segment the state machine says is current.
  const seg = state.reply && state.phase === 'speaking' ? state.reply.segments[state.index] : null;
  const key = speakKey(state);
  useEffect(() => {
    if (!seg) return;
    let cancelled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const block = isBlock(seg);
    const done = () => { if (!cancelled) dispatch({ type: 'utteranceDone' }); };
    const say = () => {
      if (cancelled || isRecording()) return;
      // Only playsInSilentMode: this call resets every field it omits, and
      // the mic's own recording mode must not be touched. `say` never runs while recording.
      setAudioModeAsync({ playsInSilentMode: true }).catch(() => {});
      Speech.speak(utteranceFor(seg), {
        onDone: () => {
          if (cancelled) return;
          if (block) timers.push(setTimeout(done, CUE_PAUSE_MS));
          else done();
        },
        onError: done,
      });
    };
    if (block) timers.push(setTimeout(say, CUE_PAUSE_MS));
    else say();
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

  if (state.phase === 'idle' || !state.reply) return null;
  if (state.phase === 'ready') {
    return (
      <Pressable onPress={() => dispatch({ type: 'play' })} accessibilityRole="button"
        style={[styles.chip, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.text }}>reply ready ▶</Text>
      </Pressable>
    );
  }
  const current = state.reply.segments[state.index];
  return (
    <View style={[styles.sheet, { bottom: bottomOffset, backgroundColor: colors.page, borderColor: colors.border }]}>
      {isBlock(current) ? (
        <>
          <Text style={[styles.label, { color: colors.muted }]}>{utteranceFor(current)}</Text>
          <ScrollView style={[styles.block, { backgroundColor: colors.card }]}>
            <Text selectable style={[styles.code, { color: colors.text }]}>{current.text}</Text>
          </ScrollView>
          <View style={styles.row}>
            <Pressable onPress={() => Clipboard.setStringAsync(current.text).catch(() => {})} style={styles.button}>
              <Text style={{ color: colors.text }}>Copy</Text>
            </Pressable>
            <Pressable onPress={() => dispatch({ type: 'continue' })} disabled={state.phase !== 'waiting'} style={styles.button}>
              <Text style={{ color: state.phase === 'waiting' ? colors.text : colors.muted }}>Continue</Text>
            </Pressable>
          </View>
        </>
      ) : (
        <Text style={[styles.prose, { color: colors.text }]} numberOfLines={6}>{current.text}</Text>
      )}
      <View style={styles.row}>
        <Pressable onPress={() => dispatch({ type: 'replay' })} style={styles.button}><Text style={{ color: colors.muted }}>Replay</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'skip' })} style={styles.button}><Text style={{ color: colors.muted }}>Skip</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}><Text style={{ color: colors.muted }}>Close</Text></Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '55%', borderTopWidth: 1, padding: 12, gap: 8 },
  chip: { position: 'absolute', right: 12, bottom: 84, borderWidth: 1, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 8 },
  label: { fontSize: 13 },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12 },
  prose: { fontSize: 15, lineHeight: 21 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
